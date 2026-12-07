"""Full trading-day observed-minute equivalence and incremental transfer measurements."""
import json
import os
from pathlib import Path
import time

import pandas as pd
from pandas.testing import assert_frame_equal
import psutil
import pytest

from factorlab.integrations.alpaca.market_data.cache import MarketCache, Series
from factorlab.integrations.alpaca.market_data.inputs import Instrument, normalize_bars
from factorlab.integrations.alpaca.market_data.sessions import AlpacaSessionCalendar
from factorlab.integrations.alpaca.scheduling import aggregate_minutes


def test_full_day_multisecurity_incremental_matches_full_capture(tmp_path):
    calendar = AlpacaSessionCalendar([
        dict(date='2026-12-04', open='09:30', close='16:00'),
        dict(date='2026-12-07', open='09:30', close='16:00')],
        coverage_start='2026-12-04', coverage_end='2026-12-07')
    day = pd.Timestamp('2026-12-07')
    begin, finish = calendar.day_bounds(day)
    phases = ['OVERNIGHT', 'PRE_MARKET', 'REGULAR', 'POST_MARKET']
    instruments = [Instrument(symbol.lower(), symbol, finish) for symbol in ('SPY', 'QQQ', 'AAPL')]
    policy = dict(version='EXH_V1', decision_phases=phases)
    cache_root = tmp_path / 'cache'
    cache = MarketCache(cache_root, max_cached=4)
    process = psutil.Process()
    stats = {name: dict(requests=0, rows=0, bytes=0, duplicate_rows=0) for name in ('incremental', 'full')}
    seen = {name: set() for name in stats}
    peaks = dict(rss_bytes=process.memory_info().rss, cache_bytes=0)
    refresh_times = []
    scheduling_seconds = 0.0
    incremental_seconds = 0.0
    baseline_seconds = 0.0
    first_frozen = None
    restart_count = 0
    comparisons = 0
    wall = time.perf_counter()
    cpu = time.process_time()
    current = begin
    phase_bounds = []
    closed_tail_requests = 0
    while current < finish:
        window = calendar.phase_at(current)
        phase_bounds.append(window)
        current = window.end
    assert [window.phase for window in phase_bounds] == phases
    assert finish - begin == pd.Timedelta(hours=24)

    for phase_index, window in enumerate(phase_bounds):
        phase_start = window.start.tz_convert('UTC')
        phase_end = window.end.tz_convert('UTC')
        # One-minute cadence includes midnight and every phase transition; the
        # remainder is a bounded full-day sequence, not a wall-clock soak test.
        checkpoints = set(pd.date_range(phase_start + pd.Timedelta(minutes=1),
            min(phase_end, phase_start + pd.Timedelta(minutes=20)), freq='min'))
        checkpoints.update(pd.date_range(phase_start + pd.Timedelta(minutes=30), phase_end, freq='30min'))
        checkpoints.add(phase_end)
        if phase_index == 0:
            midnight = pd.Timestamp('2026-12-07').tz_localize(calendar.timezone).tz_convert('UTC')
            checkpoints.update([midnight, midnight + pd.Timedelta(minutes=1)])
        for cutoff in sorted(checkpoints):
            started = time.perf_counter()
            age = int((cutoff-phase_start).total_seconds() // 60)
            for security_index, instrument in enumerate(instruments):
                stamps = pd.date_range(phase_start, cutoff, freq='min', inclusive='left')
                rows = []
                for minute_index, stamp in enumerate(stamps):
                    # Actual absence remains absent until the source supplies it.
                    if minute_index == 1 and age < 18:
                        continue
                    value = 100 + security_index * 10 + minute_index / 100
                    # A late updatedBars-style replacement has the original bar key.
                    if minute_index == 10 and age >= 13:
                        value += 0.125
                    rows.append(dict(symbol=instrument.symbol, t=stamp.isoformat(),
                        o=value, h=value+1, l=value-1, c=value+0.25, v=100+minute_index))
                feed = 'boats' if window.phase == 'OVERNIGHT' else 'iex'
                def fetch(a, b, *, mode='incremental'):
                    selected = [row for row in rows if a <= pd.Timestamp(row['t']) < b]
                    totals = stats[mode]
                    totals['requests'] += 1
                    totals['rows'] += len(selected)
                    totals['bytes'] += len(json.dumps(selected, separators=(',', ':')).encode())
                    for row in selected:
                        key = (instrument.instrument_id, window.phase, row['t'])
                        totals['duplicate_rows'] += key in seen[mode]
                        seen[mode].add(key)
                    return normalize_bars(selected, instrument, calendar=calendar, timeframe='1Min',
                        received_at=cutoff, feed=feed, allowed_phases=[window.phase])
                series = Series(instrument.instrument_id, instrument.symbol, '1Min', feed, 'raw',
                    '2026-12-07', f'{window.phase}:{day.date()}:{phase_start.isoformat()}')
                refresh_started = time.perf_counter()
                actual, metadata = cache.update_minutes(series, fetch, start=phase_start,
                    end=cutoff, trading_date=day, calendar_version=calendar.version,
                    captured_at=cutoff, phase_end=phase_end)
                incremental_seconds += time.perf_counter() - refresh_started
                baseline_started = time.perf_counter()
                baseline = fetch(phase_start, cutoff, mode='full')
                baseline_seconds += time.perf_counter() - baseline_started
                economics = ['instrument_id', 'session', 'phase', 'opened_at', 'closed_at',
                             'open', 'high', 'low', 'close', 'volume', 'complete', 'feed']
                assert_frame_equal(actual[economics].reset_index(drop=True),
                    baseline[economics].reset_index(drop=True), check_dtype=False, check_freq=False)
                scheduling_started = time.perf_counter()
                actual_bars = aggregate_minutes(actual, calendar=calendar, interval_seconds=300,
                    now=cutoff, phase_policy=policy)
                scheduling_seconds += time.perf_counter() - scheduling_started
                full_bars = aggregate_minutes(baseline, calendar=calendar, interval_seconds=300,
                    now=cutoff, phase_policy=policy)
                assert_frame_equal(actual_bars[economics].reset_index(drop=True),
                    full_bars[economics].reset_index(drop=True), check_dtype=False, check_freq=False)
                if age < 18 and age >= 2:
                    assert (phase_start + pd.Timedelta(minutes=1)).isoformat() in metadata['minute_state']['missing']
                if age >= 18:
                    assert metadata['minute_state']['missing'] == []
                if first_frozen is None and age == 10:
                    first_frozen = json.loads(actual_bars.to_json(orient='records', date_format='iso'))
                    frozen_copy = json.dumps(first_frozen, sort_keys=True)
                if first_frozen is not None:
                    assert json.dumps(first_frozen, sort_keys=True) == frozen_copy
                comparisons += 1
                if cutoff == phase_end:
                    before = stats['incremental']['requests']
                    cache.update_minutes(series, fetch, start=phase_start, end=cutoff,
                        trading_date=day, calendar_version=calendar.version,
                        captured_at=cutoff + pd.Timedelta(minutes=15), phase_end=phase_end)
                    closed_tail_requests += stats['incremental']['requests'] - before
                    before = stats['incremental']['requests']
                    cache = MarketCache(cache_root, max_cached=4)
                    for hours in (1, 2, 24):
                        closed, _ = cache.update_minutes(series, fetch, start=phase_start, end=cutoff,
                            trading_date=day, calendar_version=calendar.version,
                            captured_at=cutoff + pd.Timedelta(hours=hours), phase_end=phase_end)
                        assert_frame_equal(closed[economics].reset_index(drop=True),
                            baseline[economics].reset_index(drop=True), check_dtype=False, check_freq=False)
                    assert stats['incremental']['requests'] == before
            if age == 18 or cutoff == phase_end or (phase_index == 0 and cutoff.hour == 0):
                cache = MarketCache(cache_root, max_cached=4)
                restart_count += 1
            refresh_times.append(time.perf_counter()-started)
            peaks['rss_bytes'] = max(peaks['rss_bytes'], process.memory_info().rss)
            peaks['cache_bytes'] = max(peaks['cache_bytes'], sum(p.stat().st_size for p in cache_root.rglob('*') if p.is_file()))
    pointers = list(cache_root.glob('*.json'))
    assert len(pointers) == len(instruments) * len(phases)
    assert len([p for p in cache_root.iterdir() if p.is_dir()]) == len(pointers)
    assert stats['incremental']['rows'] < stats['full']['rows']
    report = dict(scope='offline normalized REST-response replay; unconstrained Windows process, not Paper or Linux capacity',
        trading_date=str(day.date()), symbols=[i.symbol for i in instruments], phases=phases,
        observed_day_minutes=1440, cadence='first20 minutes per phase at1min; remaining30min with midnight checkpoints',
        comparisons=comparisons, cache_restarts=restart_count, transfer=stats,
        closed_tail_requests=closed_tail_requests, skipped_closed_tail_requests=36,
        peaks=peaks, cache_series=len(pointers), wall_seconds=time.perf_counter()-wall,
        cpu_seconds=time.process_time()-cpu, incremental_cache_seconds=incremental_seconds,
        full_normalization_seconds=baseline_seconds, incremental_aggregation_seconds=scheduling_seconds,
        frozen_scope='detached JSON snapshot only; persisted strategy-event freezing is tested separately',
        refresh_seconds=dict(max=max(refresh_times),
        mean=sum(refresh_times)/len(refresh_times)),
        duplicate_row_reduction=1-stats['incremental']['duplicate_rows']/stats['full']['duplicate_rows'])
    destination = Path(os.environ.get('EXH_MINUTE_MEASUREMENT', str(tmp_path/'measurement.json')))
    destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report), flush=True)


def test_permanent_no_trade_hole_is_retried_and_suppresses_aggregate(tmp_path):
    calendar = AlpacaSessionCalendar([dict(date='2026-12-07', open='09:30', close='16:00')],
        coverage_start='2026-12-07', coverage_end='2026-12-07')
    start = pd.Timestamp('2026-12-07T14:30Z')
    instrument = Instrument('spy', 'SPY', start)
    series = Series('spy', 'SPY', '1Min', 'iex', 'raw', '2026-12-07', 'REGULAR:2026-12-07')
    calls = []
    stop = start + pd.Timedelta(minutes=30)
    def fetch(a, b):
        calls.append((a, b))
        return normalize_bars([dict(t=t.isoformat(), o=100, h=101, l=99, c=100, v=1)
            for t in pd.date_range(a, b, freq='min', inclusive='left')
            if t != start + pd.Timedelta(minutes=1)], instrument,
            calendar=calendar, timeframe='1Min', received_at=stop, feed='iex',
            allowed_phases=['REGULAR'])
    cache = MarketCache(tmp_path)
    frozen_provider = None
    for minute in (30, 31, 32):
        stop = start + pd.Timedelta(minutes=minute)
        frame, metadata = cache.update_minutes(series, fetch, start=start, end=stop,
            trading_date='2026-12-07', calendar_version=calendar.version, captured_at=stop)
        assert metadata['minute_state']['missing'] == [(start + pd.Timedelta(minutes=1)).isoformat()]
        bars = aggregate_minutes(frame, calendar=calendar, interval_seconds=300, now=stop,
            phase_policy=dict(decision_phases=['REGULAR']))
        assert not bars.opened_at.eq(start).any()
        if frozen_provider is None:
            frozen_provider = cache.provider(series)
        else:
            frozen = frozen_provider.read('2026-12-07', '2026-12-07')
            assert len(frozen) == 29
            assert frozen.closed_at.max() == start + pd.Timedelta(minutes=30)
        cache = MarketCache(tmp_path)
    assert calls.count((start + pd.Timedelta(minutes=1), start + pd.Timedelta(minutes=2))) == 2
    assert len(calls) == 5  # Each later refresh needs both the old hole and revision tail.
    cache.update_minutes(series, fetch, start=start, end=stop,
        trading_date='2026-12-07', calendar_version=calendar.version,
        captured_at=stop + pd.Timedelta(minutes=15), phase_end=stop)
    calls.clear()
    frame, metadata = MarketCache(tmp_path).update_minutes(series, fetch, start=start, end=stop,
        trading_date='2026-12-07', calendar_version=calendar.version,
        captured_at=stop + pd.Timedelta(hours=1), phase_end=stop)
    assert calls == [(start + pd.Timedelta(minutes=1), start + pd.Timedelta(minutes=2))]
    assert metadata['minute_state']['missing'] == [(start + pd.Timedelta(minutes=1)).isoformat()]


@pytest.mark.parametrize('closed', [False, True])
def test_stream_revision_outside_tail_survives_restart_and_older_replay(tmp_path, closed):
    calendar = AlpacaSessionCalendar([dict(date='2026-12-07', open='09:30', close='16:00')],
        coverage_start='2026-12-07', coverage_end='2026-12-07')
    start = pd.Timestamp('2026-12-07T14:30Z')
    stop = start + pd.Timedelta(minutes=60)
    instrument = Instrument('spy', 'SPY', start)
    series = Series('spy', 'SPY', '1Min', 'iex', 'raw', '2026-12-07', 'REGULAR:2026-12-07')

    def normalized(rows, received):
        return normalize_bars(rows, instrument, calendar=calendar, timeframe='1Min',
            received_at=received, feed='iex', allowed_phases=['REGULAR'])

    def fetch(a, b):
        return normalized([dict(t=t.isoformat(), o=100, h=101, l=99, c=100, v=1)
            for t in pd.date_range(a, b, freq='min', inclusive='left')], stop)

    def update(cache, observations=None):
        return cache.update_minutes(series, fetch, start=start, end=stop,
            trading_date='2026-12-07', calendar_version=calendar.version,
            captured_at=stop + pd.Timedelta(minutes=15) if closed else stop,
            observations=observations, phase_end=stop if closed else None)

    update(MarketCache(tmp_path))
    received = stop + pd.Timedelta(seconds=1)
    correction = normalized([dict(t=start.isoformat(), o=100, h=102, l=99, c=102, v=2)], received)

    def observations(cursor):
        assert cursor == ''
        return correction, received.isoformat()

    actual, metadata = update(MarketCache(tmp_path), observations)
    assert actual.loc[actual.opened_at.eq(start), 'close'].item() == 102
    assert metadata['minute_state']['observation_cursor'] == received.isoformat()

    def replay(cursor):
        assert cursor == received.isoformat()
        return normalized([dict(t=start.isoformat(), o=100, h=101, l=99, c=100, v=1)], stop), cursor

    actual, _ = update(MarketCache(tmp_path), replay)
    assert actual.loc[actual.opened_at.eq(start), 'close'].item() == 102
