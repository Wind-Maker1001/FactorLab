"""Yahoo-only append acquisition anchored to the original frozen research history."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

import numpy as np
import pandas as pd

from factorlab.experiments.maintenance import NotReady, Work, encode, instant
from factorlab.experiments.ridge_workloads import RIDGE_INPUTS


def extend_history(baseline, payload, session):
    chart = payload['chart']
    if chart.get('error') or not chart.get('result'):
        raise NotReady('Yahoo chart data unavailable')
    result = chart['result'][0]
    index = pd.to_datetime(result['timestamp'], unit='s', utc=True).tz_convert('America/New_York').tz_localize(None).normalize()
    quote_data = result['indicators']['quote'][0]
    adjusted = np.asarray(result['indicators']['adjclose'][0]['adjclose'], dtype=float)
    frame = pd.DataFrame({name: quote_data[name] for name in ('open', 'high', 'low', 'close', 'volume')}, index=index)
    frame['adjusted'] = adjusted
    day = pd.Timestamp(session)
    frame = frame.loc[frame.index <= day]
    if frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
        raise ValueError('Yahoo sessions must be unique and increasing')
    if day not in frame.index or not np.isfinite(frame.loc[day, 'adjusted']):
        raise NotReady('Yahoo first monthly session close has not arrived')
    overlap = baseline.index.intersection(frame.index)
    if overlap.empty:
        raise ValueError('Yahoo extension lacks original-history overlap')
    ratios = baseline.loc[overlap, 'close'] / frame.loc[overlap, 'adjusted']
    if not np.isfinite(ratios).all() or (ratios <= 0).any():
        raise ValueError('Invalid Yahoo adjustment anchor')
    anchor = float(ratios.median())
    if not np.allclose(ratios, anchor, rtol=1e-7, atol=1e-10):
        raise ValueError('Yahoo overlap adjustment ratios are inconsistent')
    appended = frame.loc[frame.index > baseline.index[-1]].copy()
    if not np.isfinite(appended[['open', 'high', 'low', 'close', 'volume', 'adjusted']]).all().all():
        raise NotReady('Yahoo extension contains incomplete daily bars')
    appended['factor'] = appended['adjusted'] * anchor / appended['close']
    appended['close'] = appended['adjusted'] * anchor
    return pd.concat([baseline, appended[list(baseline.columns)]])


class YahooSnapshotHandler:
    def prepare(self, context):
        config = context['configuration']
        if instant(context['now']) < instant(context['due_at']):
            raise NotReady('First monthly session has not closed')
        root = Path(config['research_history_root']).resolve()
        inputs = {}
        for symbol in sorted(RIDGE_INPUTS):
            name = 'benchmark.parquet' if symbol == '^SP500TR' else symbol + '.parquet'
            inputs[name] = sha256((root / name).read_bytes()).hexdigest()
        return Work(inputs=inputs, parameters=dict(period=context['period'], session=context['session'],
                    due_at=context['due_at'], deadline=context['deadline'], provider='yahoo'),
                    payload=dict(history_root=str(root), snapshot_root=config['snapshot_root']))

    def recover(self, work, directory, operation):
        path = Path(work.payload['snapshot_root']) / work.parameters['period'] / 'snapshot.json'
        if path.exists():
            return dict(snapshot_path=str(path.resolve()))
        return None

    def execute(self, work, directory, operation):
        from urllib.error import HTTPError, URLError
        from urllib.parse import urlencode, quote
        from urllib.request import Request, urlopen

        existing = self.recover(work, directory, operation)
        if existing is not None:
            return existing
        now = datetime.now(timezone.utc)
        if now < instant(work.parameters['due_at']):
            raise NotReady('First monthly session has not closed')
        if now >= instant(work.parameters['deadline']):
            raise ValueError('Monthly acquisition deadline passed')
        attempt = directory / ('raw-' + uuid4().hex)
        attempt.mkdir()
        history_root = Path(work.payload['history_root'])
        receipt = []
        inputs = {}
        for symbol in sorted(RIDGE_INPUTS):
            name = 'benchmark.parquet' if symbol == '^SP500TR' else symbol + '.parquet'
            path = history_root / name
            if sha256(path.read_bytes()).hexdigest() != work.inputs[name]:
                raise ValueError('Original research history changed')
            baseline = pd.read_parquet(path)
            start = baseline.index[-1] - pd.Timedelta(days=45)
            end = pd.Timestamp(work.parameters['session']) + pd.Timedelta(days=1)
            query = urlencode(dict(period1=int(start.tz_localize('America/New_York').timestamp()),
                                   period2=int(end.tz_localize('America/New_York').timestamp()), interval='1d', events='history'))
            url = 'https://query1.finance.yahoo.com/v8/finance/chart/' + quote(symbol, safe='') + '?' + query
            request = Request(url, headers={'User-Agent': 'FactorLab-Research/1.0'})
            try:
                with urlopen(request, timeout=30) as response:
                    raw = response.read(16 * 1024 * 1024 + 1)
            except HTTPError as error:
                if error.code in (404, 408, 429, 500, 502, 503, 504):
                    raise NotReady('Yahoo chart temporarily unavailable') from error
                raise ValueError('Yahoo chart HTTP contract failure') from error
            except (URLError, TimeoutError) as error:
                raise NotReady('Yahoo chart temporarily unavailable') from error
            if len(raw) > 16 * 1024 * 1024:
                raise ValueError('Yahoo chart response exceeds bound')
            raw_directory = attempt / (name + '-raw')
            raw_directory.mkdir()
            raw_path = raw_directory / 'response.json'
            raw_path.write_bytes(raw)
            acquired_at = datetime.now(timezone.utc).isoformat()
            extended = extend_history(baseline, json.loads(raw), work.parameters['session'])
            from factorlab.cross_market.calendar import us_calendar
            begin = baseline.index[-1] + pd.Timedelta(days=1)
            sessions = us_calendar(begin, pd.Timestamp(work.parameters['session'])).schedule.index
            if not sessions.isin(extended.index).all() or not np.isfinite(extended.loc[sessions, 'close']).all():
                raise NotReady('Yahoo extension is missing a completed exchange session')
            extended.to_parquet(attempt / name)
            inputs[symbol] = name
            receipt.append(dict(symbol=symbol, url=url, acquired_at=acquired_at,
                                sha256=sha256(raw).hexdigest(), raw_file=raw_path.relative_to(attempt).as_posix()))
        available_at = datetime.now(timezone.utc).isoformat()
        snapshot = dict(inputs=inputs, available_at=available_at, knowledge_cutoff=available_at,
                        benchmark_series='^SP500TR', acquisition=receipt, original_history_sha256=work.inputs)
        (attempt / 'snapshot.json').write_text(encode(snapshot), encoding='utf-8')
        destination = Path(work.payload['snapshot_root']) / work.parameters['period']
        destination.parent.mkdir(parents=True, exist_ok=True)
        attempt.rename(destination)
        return dict(snapshot_path=str((destination / 'snapshot.json').resolve()))
