"""Observed USD-M OI snapshots; acquisition knowledge is not historical publication."""
from io import BytesIO
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import numpy as np
import pandas as pd

from factorlab.data.evidence import archive_bytes, sha256, utc_now
from factorlab.integrations.binance.client import urllib_transport, _write_json
from factorlab.integrations.binance.market import symbol_name

SOURCE = 'BINANCE_VISION_USDM_METRICS'
COLUMNS = ['symbol', 'observation_time', 'available_at', 'open_interest',
           'open_interest_notional', 'unit', 'notional_unit', 'source']


def validate_observations(frame, symbol):
    """Validate observed values and explicit first-acquisition knowledge times."""
    frame = frame[COLUMNS].copy()
    for column in ['observation_time', 'available_at']:
        frame[column] = pd.to_datetime(frame[column], utc=True)
    values = frame[['open_interest', 'open_interest_notional']].astype(float)
    if (frame[['observation_time', 'available_at']].isna().any().any()
            or not frame.symbol.eq(symbol).all()
            or frame.observation_time.duplicated().any()
            or (frame.available_at < frame.observation_time).any()
            or not np.isfinite(values.open_interest).all()
            or values.open_interest.lt(0).any()
            or (~np.isfinite(values.open_interest_notional.dropna())).any()
            or values.open_interest_notional.lt(0).any()
            or not frame.unit.eq('BASE_ASSET').all()
            or not frame.notional_unit.eq('USDT').all()
            or not frame.source.eq(SOURCE).all()):
        raise ValueError('invalid USD-M OI observations or time/unit identity')
    frame[values.columns] = values
    return frame.sort_values('observation_time').reset_index(drop=True)


def normalize_metrics(content, symbol, day, acquired_at):
    """Decode a daily official archive in memory, never extract archive paths."""
    symbol_name(symbol)
    if not symbol.endswith('USDT'):
        raise ValueError('only USDT-quoted USD-M metrics are supported')
    with ZipFile(BytesIO(content)) as archive:
        expected = f'{symbol}-metrics-{day}.csv'
        if archive.namelist() != [expected]:
            raise ValueError('unexpected metrics archive members')
        raw = pd.read_csv(BytesIO(archive.read(expected)))
    frame = raw.rename(columns={'create_time': 'observation_time',
        'sum_open_interest': 'open_interest', 'sum_open_interest_value': 'open_interest_notional'})
    frame['available_at'] = acquired_at
    frame['unit'], frame['notional_unit'], frame['source'] = 'BASE_ASSET', 'USDT', SOURCE
    frame = validate_observations(frame[COLUMNS].drop_duplicates(), symbol)
    start = pd.Timestamp(day, tz='UTC')
    if not (frame.observation_time.ge(start) & frame.observation_time.lt(start + pd.Timedelta(days=1))).all():
        raise ValueError('metrics observations outside requested UTC day')
    if (frame.observation_time.astype('int64') % pd.Timedelta(minutes=5).value).any():
        raise ValueError('metrics timestamps are not on a 5-minute grid')
    return frame


class MetricsArchive:
    """Receipt-backed daily downloads; cached observations retain acquisition time."""

    def __init__(self, root, *, transport=urllib_transport, now=utc_now, timeout=30):
        self.root, self.transport, self.now = Path(root).resolve(), transport, now
        self.timeout = timeout

    def day(self, symbol, day, *, revise=False):
        symbol_name(symbol)
        if not symbol.endswith('USDT'):
            raise ValueError('only USDT-quoted USD-M metrics are supported')
        timestamp = pd.Timestamp(day, tz='UTC')
        if timestamp != timestamp.normalize() or timestamp >= pd.Timestamp(self.now()).normalize():
            raise ValueError('require a completed UTC date')
        day = timestamp.strftime('%Y-%m-%d')
        url = f'https://data.binance.vision/data/futures/um/daily/metrics/{symbol}/{symbol}-metrics-{day}.zip'
        requests = self.root / 'requests'
        requests.mkdir(parents=True, exist_ok=True)
        cache = requests / (sha256(url.encode()) + '.json')
        if cache.exists() and not revise:
            receipt = json.loads(cache.read_text())
            body = (self.root / receipt['raw_path']).read_bytes()
            if sha256(body) != receipt['sha256']:
                raise ValueError('cached metrics response digest mismatch')
        else:
            response = self.transport(url, self.timeout)
            acquired = self.now()
            artifact = archive_bytes(response.body, self.root / 'raw' / uuid4().hex, SOURCE, url, acquired)
            receipt = dict(endpoint='visionMetrics', params={'symbol': symbol, 'day': day},
                url=url, status=response.status, acquired_at=acquired, sha256=artifact.sha256,
                raw_path=Path(artifact.path).relative_to(self.root).as_posix(), headers=response.headers)
            _write_json(requests / (uuid4().hex + '.json'), receipt)
            if response.status == 200:
                normalize_metrics(response.body, symbol, day, acquired)
                _write_json(cache, receipt)
            elif response.status != 404:
                raise ValueError(f'metrics archive HTTP {response.status}: {url}')
            body = response.body
        if receipt['status'] == 404:
            return pd.DataFrame(columns=COLUMNS), receipt
        return normalize_metrics(body, symbol, day, receipt['acquired_at']), receipt


def coverage(frame, start, end):
    """Count the requested grid, including leading/trailing absence; no listing inference."""
    expected = pd.date_range(start, end, freq='5min', inclusive='left')
    observed = pd.DatetimeIndex(pd.to_datetime(frame.observation_time, utc=True))
    missing = expected.difference(observed)
    ranges = []
    step = pd.Timedelta(minutes=5)
    for value in missing:
        if ranges and ranges[-1][1] == value.isoformat():
            ranges[-1][1] = (value + step).isoformat()
        else:
            ranges.append([value.isoformat(), (value + step).isoformat()])
    return dict(rows=len(frame), first=observed.min().isoformat() if len(observed) else None,
        last=observed.max().isoformat() if len(observed) else None, expected_rows=len(expected),
        missing_rows=len(missing), gap_ranges=ranges, scope='REQUESTED_GRID_NOT_LISTING_HISTORY')


def align_observations(frame, decisions, *, field='open_interest', retrospective=False,
                       max_age='5min'):
    """Latest strictly earlier observation, bounded age and first-acquisition knowledge.

    Retrospective mode deliberately ignores acquisition knowledge, for descriptive
    history only. It does not assert a historical provider publication time.
    """
    if field not in {'open_interest', 'open_interest_notional'}:
        raise ValueError('unsupported OI field')
    decisions = pd.DatetimeIndex(decisions)
    if decisions.tz is None or not decisions.is_monotonic_increasing:
        raise ValueError('decisions must be increasing timezone-aware instants')
    age = pd.Timedelta(max_age)
    if age <= pd.Timedelta(0):
        raise ValueError('max_age must be positive')
    observations = frame.sort_values('observation_time').copy()
    for column in ['observation_time', 'available_at']:
        observations[column] = pd.to_datetime(observations[column], utc=True)
    left = pd.DataFrame({'decision': decisions})
    # Restrict the observation search first: unavailable newer data must not hide
    # an older available observation within the allowed age.
    result = pd.Series(np.nan, index=decisions, dtype=float)
    if retrospective:
        merged = pd.merge_asof(left, observations, left_on='decision', right_on='observation_time',
                               tolerance=age, allow_exact_matches=False, direction='backward')
        return pd.Series(merged[field].to_numpy(), index=decisions)
    best = pd.Series(pd.NaT, index=decisions, dtype='datetime64[ns, UTC]')
    for timestamp, batch in observations.groupby('available_at', sort=True):
        eligible = left.loc[left.decision > timestamp]
        if eligible.empty:
            continue
        merged = pd.merge_asof(eligible, batch.sort_values('observation_time'), left_on='decision',
            right_on='observation_time', tolerance=age, allow_exact_matches=False, direction='backward')
        values = pd.Series(merged[field].to_numpy(), index=pd.DatetimeIndex(merged.decision))
        # Acquisitions may arrive out of observation order; select latest observation.
        observed = pd.Series(pd.to_datetime(merged.observation_time, utc=True).array, index=values.index)
        take = observed.notna() & (best.loc[values.index].isna() | observed.gt(best.loc[values.index]))
        result.loc[values.index[take]] = values.loc[take]
        best.loc[values.index[take]] = observed.loc[take]
    return result
