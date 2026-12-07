"""Immutable market-data vintages with an atomic active-generation pointer."""
from collections import OrderedDict
from contextlib import nullcontext
from dataclasses import dataclass, asdict
import hashlib
import io
import json
import os
import shutil
from pathlib import Path
import uuid

import pandas as pd

from factorlab.cross_market.data import ParquetDataProvider
from factorlab.data.publication import publication_lock


@dataclass(frozen=True)
class Series:
    instrument_id: str
    symbol: str
    timeframe: str
    feed: str
    adjustment: str
    asof: str
    session_scope: str = 'vendor'

    @property
    def key(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


class MarketCache:
    def __init__(self, root, *, max_cached=32):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._max_cached = max(0, int(max_cached))
        self._frames = OrderedDict()

    def _cache_put(self, cache_key, frame):
        if self._max_cached <= 0:
            return
        self._frames[cache_key] = frame
        self._frames.move_to_end(cache_key)
        while len(self._frames) > self._max_cached:
            self._frames.popitem(last=False)

    def load(self, series):
        with publication_lock(self.root, series.key):
            return self._load(series)

    def _load(self, series):
        pointer = self.root / (series.key + '.json')
        if not pointer.exists():
            return pd.DataFrame(), None
        metadata = json.loads(pointer.read_text())
        if metadata['series'] != asdict(series):
            raise ValueError('cache series mismatch')
        name = metadata['generation']
        if Path(name).name != name:
            raise ValueError('invalid cache generation path')
        payload = (self.root / name / 'bars.parquet').read_bytes()
        if hashlib.sha256(payload).hexdigest() != metadata['sha256']:
            raise ValueError('cache generation integrity failure')
        cache_key = (series.key, name, metadata['sha256'])
        cached = self._frames.get(cache_key)
        if cached is not None:
            self._frames.move_to_end(cache_key)
            return cached.copy(), metadata
        frame = pd.read_parquet(io.BytesIO(payload))
        self._cache_put(cache_key, frame)
        return frame.copy(), metadata

    def publish(self, series, rows, *, start, end, calendar_version, captured_at,
                minute_state=None, _locked=False):
        """Replace an interval; adjustment or calendar revisions require the old window."""
        start, end = pd.Timestamp(start), pd.Timestamp(end)
        if start > end:
            raise ValueError('reversed capture range')
        with nullcontext() if _locked else publication_lock(self.root, series.key):
            old, previous = self._load(series)
            if previous and (series.adjustment != 'raw'
                             or previous['calendar_version'] != calendar_version):
                if start > pd.Timestamp(previous['start']) or end < pd.Timestamp(previous['end']):
                    raise ValueError('adjusted history or calendar revision requires full-window refresh')
            frame = rows.copy()
            if not {'date', 'instrument_id', 'event_at'} <= set(frame.columns):
                raise ValueError('market cache requires date, identity and event key')
            if not frame.instrument_id.eq(series.instrument_id).all():
                raise ValueError('cache identity mismatch')
            frame['date'] = pd.to_datetime(frame.date)
            if not frame.date.between(start, end).all():
                raise ValueError('response outside requested dates')
            if frame.duplicated(['instrument_id', 'event_at']).any():
                raise ValueError('duplicate source observations')
            if previous:
                old = old.loc[~old.date.between(start, end)]
                frame = pd.concat([old, frame], ignore_index=True)
            frame = frame.sort_values(['date', 'event_at']).reset_index(drop=True)
            generation = series.key + '-' + uuid.uuid4().hex
            folder = self.root / generation
            folder.mkdir()
            payload = frame.to_parquet(index=False)
            with (folder / 'bars.parquet').open('xb') as output:
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
            metadata = {'series': asdict(series), 'generation': generation,
                        'predecessor': previous['generation'] if previous else None,
                        'start': str(min(start, pd.Timestamp(previous['start'])) if previous else start),
                        'end': str(max(end, pd.Timestamp(previous['end'])) if previous else end),
                        'requests': (previous['requests'] if previous else []) + [[str(start), str(end)]],
                        'calendar_version': calendar_version, 'captured_at': str(captured_at),
                        'sha256': hashlib.sha256(payload).hexdigest(), 'rows': len(frame)}
            if minute_state is not None:
                metadata['minute_state'] = minute_state
                metadata['requests'] = [[str(start), str(end)]]
            (folder / 'manifest.json').write_text(json.dumps(metadata, sort_keys=True))
            temporary = self.root / (generation + '.pointer')
            with temporary.open('x') as output:
                json.dump(metadata, output, sort_keys=True)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, self.root / (series.key + '.json'))
            self._cache_put((series.key, generation, metadata['sha256']), frame.copy())
            return metadata

    def update_minutes(self, series, fetch, *, start, end, trading_date,
                       calendar_version, captured_at, revision_minutes=15, observations=None,
                       phase_end=None):
        """Requery absent minutes and a revision tail; request coverage is not observation."""
        with publication_lock(self.root, series.key):
            result = self._update_minutes(series, fetch, start=start, end=end,
                trading_date=trading_date, calendar_version=calendar_version,
                captured_at=captured_at, revision_minutes=revision_minutes,
                observations=observations, phase_end=phase_end)
        self._prune_minutes()
        return result

    def _update_minutes(self, series, fetch, *, start, end, trading_date,
                        calendar_version, captured_at, revision_minutes, observations, phase_end):
        start, end = (pd.Timestamp(value).tz_convert('UTC') for value in (start, end))
        old, previous = self._load(series)
        observation_cursor = previous.get('minute_state', {}).get('observation_cursor', '') if previous else ''
        incoming = None
        if observations is not None:
            incoming, observation_cursor = observations(observation_cursor)
        expected = pd.date_range(start, end, freq='min', inclusive='left')
        observed_frames = [frame for frame in (old, incoming)
                           if frame is not None and not frame.empty]
        observed = pd.DatetimeIndex([], tz=start.tz)
        for frame in observed_frames:
            observed = observed.union(pd.DatetimeIndex(frame.loc[frame.complete, 'opened_at']))
        missing = expected.difference(observed)
        previous_state = previous.get('minute_state', {}) if previous else {}
        close_ready = (phase_end is not None and end >= pd.Timestamp(phase_end)
                       and pd.Timestamp(captured_at) >= pd.Timestamp(phase_end)
                       + pd.Timedelta(minutes=revision_minutes))
        sealed_tail = (close_ready and previous_state.get('closed_tail_refreshed', False)
                       and pd.Timestamp(previous_state['end']) >= end)
        tail = max(start, end - pd.Timedelta(minutes=revision_minutes))
        needed = (missing if sealed_tail else missing.union(expected[expected >= tail])).sort_values()
        if series.adjustment != 'raw':
            needed = expected
        ranges = []
        for stamp in needed:
            if ranges and ranges[-1][1] == stamp:
                ranges[-1] = (ranges[-1][0], stamp + pd.Timedelta(minutes=1))
            else:
                ranges.append((stamp, stamp + pd.Timedelta(minutes=1)))
        if (not ranges and (incoming is None or incoming.empty)
                and previous_state.get('observation_cursor', '') == observation_cursor):
            return old, previous
        updates = [fetch(a, b) for a, b in ranges]
        frames = ([old] if not old.empty else []) + updates
        if incoming is not None and not incoming.empty:
            frames.append(incoming)
        if not frames:
            return self._load(series)
        populated = [frame for frame in frames if not frame.empty]
        frame = pd.concat(populated, ignore_index=True) if populated else frames[0].copy()
        frame = frame.loc[(frame.opened_at >= start) & (frame.closed_at <= end)]
        if 'received_at' in frame:
            frame = frame.sort_values('received_at', kind='stable')
        frame = frame.drop_duplicates(['instrument_id', 'event_at'], keep='last')
        absent = expected.difference(pd.DatetimeIndex(frame.loc[frame.complete, 'opened_at']))
        state = dict(trading_date=str(pd.Timestamp(trading_date).date()),
                     start=start.isoformat(), end=end.isoformat(),
                     missing=[stamp.isoformat() for stamp in absent],
                     revision_minutes=revision_minutes, observation_cursor=observation_cursor,
                     closed_tail_refreshed=bool(close_ready))
        metadata = self.publish(series, frame, start=trading_date, end=trading_date,
                                calendar_version=calendar_version, captured_at=captured_at,
                                minute_state=state, _locked=True)
        # Frozen strategy inputs are separate persisted events, not cache generations.
        for folder in self.root.glob(series.key + '-*'):
            if folder.is_dir() and folder.name != metadata['generation']:
                shutil.rmtree(folder)
            elif folder.suffix == '.pointer':
                folder.unlink()
        for key in list(self._frames):
            if key[0] == series.key and key[1] != metadata['generation']:
                del self._frames[key]
        return self._load(series)

    def _prune_minutes(self):
        with publication_lock(self.root, 'minute-retention'):
            vintages = []
            for pointer in self.root.glob('*.json'):
                entry = json.loads(pointer.read_text())
                if 'minute_state' in entry:
                    vintages.append((entry['captured_at'], pointer, entry))
            for _, pointer, entry in sorted(vintages, key=lambda item: item[0])[:-512]:
                with publication_lock(self.root, pointer.stem):
                    current = json.loads(pointer.read_text())
                    if current['generation'] != entry['generation']:
                        continue
                    shutil.rmtree(self.root / entry['generation'])
                    pointer.unlink()
                    for key in list(self._frames):
                        if key[0] == pointer.stem:
                            del self._frames[key]

    def provider(self, series):
        with publication_lock(self.root, series.key):
            _, metadata = self._load(series)
            if metadata is None:
                raise ValueError('series not captured')
            provider = ParquetDataProvider(self.root / metadata['generation'] / 'bars.parquet', metadata['sha256'])
            if 'minute_state' in metadata:
                import pyarrow.dataset as ds
                provider.dataset = ds.dataset(provider.dataset.to_table())
            return provider

    def update(self, series, fetch, *, start, end, calendar_version, captured_at, overlap_days=5):
        """Fetch missing civil-date ranges and revalidate a raw tail; never fill bars."""
        _, previous = self.load(series)
        start, end = pd.Timestamp(start), pd.Timestamp(end)
        if (not previous or series.adjustment != 'raw'
                or previous['calendar_version'] != calendar_version):
            ranges = [(min(start, pd.Timestamp(previous['start'])) if previous else start,
                       max(end, pd.Timestamp(previous['end'])) if previous else end)]
        else:
            from factorlab.data.cache import _subtract_ranges
            covered = [(pd.Timestamp(a), pd.Timestamp(b)) for a, b in previous['requests']]
            ranges = _subtract_ranges((start, end), covered)
            ranges.append((max(start, pd.Timestamp(previous['end']) - pd.Timedelta(days=overlap_days)), end))
            ranges = [(a, b) for a, b in ranges if a <= b]
        for a, b in ranges:
            rows = fetch(a, b)
            self.publish(series, rows, start=a, end=b, calendar_version=calendar_version, captured_at=captured_at)
        return self.load(series)
