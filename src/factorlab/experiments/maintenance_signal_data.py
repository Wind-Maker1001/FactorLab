"""Actual-source monthly snapshots for the registered Ridge signal consumer."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shlex
from uuid import uuid4

import numpy as np
import pandas as pd

from factorlab.experiments.maintenance import NotReady, Work, encode, identity, instant
from factorlab.strategies.v179_v182_native import TICKERS


def extend_actual_history(baseline, incoming, *, session, fields):
    """Retain immutable baseline rows and report, rather than hide, revisions."""
    day = pd.Timestamp(session)
    incoming = incoming.loc[:day]
    if incoming.index.has_duplicates or not incoming.index.is_monotonic_increasing:
        raise ValueError('Actual-source sessions must be unique and increasing')
    if day not in incoming.index or not np.isfinite(incoming.loc[day, list(fields)].astype(float)).all():
        raise NotReady('First monthly actual-source close is incomplete')
    overlap = baseline.index.intersection(incoming.index)
    if overlap.empty:
        raise ValueError('Actual-source extension requires overlap')
    differences = baseline.loc[overlap, list(fields)].astype(float).ne(incoming.loc[overlap, list(fields)].astype(float))
    changed = differences.any(axis=1)
    revisions = [str(day.date()) for day in overlap[changed]]
    # Revised rows belong to this new immutable vintage, never to the old snapshot.
    result = pd.concat([baseline.loc[~baseline.index.isin(incoming.index)], incoming]).sort_index().loc[:day]
    return result, revisions


class ActualSnapshotHandler:
    def __init__(self, transport=None):
        self.transport = transport

    def prepare(self, context):
        config = context['configuration']
        if instant(context['now']) < instant(context['due_at']):
            raise NotReady('First monthly session has not closed')
        root = Path(config['actual_history_root']).resolve()
        # Prior immutable acquisition receipts provide history advancement, not a second registry.
        earlier = sorted(Path(config['snapshot_root']).glob('????-??/snapshot.json'))
        for path in reversed(earlier):
            if path.parent.name < context['period']:
                previous = json.loads(path.read_text(encoding='utf-8'))
                if previous['source_identity'] != config['actual_source_identity']:
                    raise ValueError('Actual-source history cannot advance across source identities')
                root = path.parent
                break
        names = [s + '.parquet' for s in TICKERS] + ['benchmark.parquet']
        hashes = {name: sha256((root / name).read_bytes()).hexdigest() for name in names}
        return Work(inputs=hashes, parameters=dict(period=context['period'], session=context['session'],
            due_at=context['due_at'], deadline=context['deadline'],
            source_identity=config['actual_source_identity']),
            payload=dict(history_root=str(root), snapshot_root=config['snapshot_root'],
                         transport=config['actual_source_transport']))

    def recover(self, work, directory, operation):
        path = Path(work.payload['snapshot_root']) / work.parameters['period'] / 'snapshot.json'
        if not path.exists():
            return None
        snapshot = json.loads(path.read_text(encoding='utf-8'))
        if snapshot['baseline_sha256'] != work.inputs or snapshot['source_identity'] != work.parameters['source_identity']:
            raise ValueError('Monthly snapshot conflicts with frozen acquisition identity')
        return dict(snapshot_path=str(path.resolve()))

    def execute(self, work, directory, operation):
        existing = self.recover(work, directory, operation)
        if existing is not None:
            return existing
        now = datetime.now(timezone.utc)
        if now < instant(work.parameters['due_at']):
            raise NotReady('First monthly session has not closed')
        if now >= instant(work.parameters['deadline']):
            raise ValueError('Monthly acquisition deadline passed')
        baseline = {}
        for name, digest in work.inputs.items():
            path = Path(work.payload['history_root']) / name
            if sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError('Actual-source baseline changed')
            baseline[name] = pd.read_parquet(path)
        start = min(frame.index.min() for frame in baseline.values())
        # Adjusted history can revise earlier splits/dividends; request its bounded
        # training history, while raw bars need only overlap plus the new suffix.
        overlap = min(frame.index.max() for frame in baseline.values()) - pd.Timedelta(days=7)
        transport = self.transport or acquire_actual_source
        response = transport(work.payload['transport'], start=start, overlap=overlap,
                             session=work.parameters['session'])
        destination = Path(work.payload['snapshot_root']) / work.parameters['period']
        destination.parent.mkdir(parents=True, exist_ok=True)
        attempt = destination.parent / ('.acquisition-' + uuid4().hex)
        attempt.mkdir()
        (attempt / 'responses.json').write_text(encode(response), encoding='utf-8')
        frames = response['frames']
        revisions, inputs = {}, {}
        for symbol in [*TICKERS, '^SP500TR']:
            name = 'benchmark.parquet' if symbol == '^SP500TR' else symbol + '.parquet'
            frame = pd.DataFrame(frames[symbol])
            frame.index = pd.to_datetime(frame.pop('session'))
            if symbol != '^SP500TR':
                for field in ('raw_close', 'raw_open', 'raw_volume', 'raw_received_at'):
                    frame[field] = frame[field].combine_first(baseline[name][field].reindex(frame.index))
                frame['adjust_ratio'] = frame.close / frame.raw_close
                frame['open'] = frame.raw_open * frame.adjust_ratio
                frame['volume'] = frame.raw_volume / frame.adjust_ratio
                for field in ('raw_received_at', 'adjusted_received_at'):
                    frame[field] = pd.to_datetime(frame[field], utc=True, format='mixed')
            fields = ('close',) if symbol == '^SP500TR' else ('close', 'open', 'volume', 'raw_close')
            extended, revised = extend_actual_history(baseline[name], frame,
                session=work.parameters['session'], fields=fields)
            from factorlab.cross_market.calendar import us_calendar
            expected = us_calendar(extended.index.min(), work.parameters['session']).schedule.index
            if not expected.isin(extended.index).all() or not np.isfinite(extended.loc[expected, 'close']).all():
                raise NotReady('Actual-source history has missing exchange sessions: ' + symbol)
            extended.to_parquet(attempt / name)
            revisions[symbol] = revised
            inputs[symbol] = name
        hashes = {name: sha256((attempt / name).read_bytes()).hexdigest() for name in inputs.values()}
        snapshot = dict(inputs=inputs, benchmark_series='^SP500TR', available_at=datetime.now(timezone.utc).isoformat(),
            knowledge_cutoff=work.parameters['due_at'], baseline_sha256=work.inputs,
            source_identity=work.parameters['source_identity'], revisions=revisions,
            input_identity=identity(dict(source=work.parameters['source_identity'], files=hashes)),
            actual_acquisition=response['acquired_at'], historical_point_in_time=False)
        (attempt / 'snapshot.json').write_text(encode(snapshot), encoding='utf-8')
        attempt.rename(destination)
        return dict(snapshot_path=str((destination / 'snapshot.json').resolve()))


def acquire_actual_source(configuration, *, start, overlap, session):
    """Read broker responses through the existing credential-bearing SSH transport."""
    from factorlab.experiments.maintenance_owner import SSHOwner
    from factorlab.integrations.alpaca.benchmark_data import YahooSP500TRProvider
    owner = SSHOwner(configuration['owner'])
    request = dict(start=str(start.date()), overlap=str(overlap.date()), session=session,
                   credential_file=configuration['credential_file'], symbols=list(TICKERS))
    source = '''import json, sys
from datetime import datetime, timezone, timedelta
from factorlab.integrations.alpaca.cloud_runtime import credential_config
from factorlab.integrations.alpaca.market_data.client import Credentials, MarketDataClient
p=json.loads(sys.stdin.readline())
c=credential_config(p['credential_file'])
client=MarketDataClient(Credentials(c.key_id,c.secret_key), feed='iex', attempts=1)
end=(datetime.fromisoformat(p['session'])+timedelta(days=1)).isoformat()+'Z'
result={}
for adjustment,start in [('raw',p['overlap']),('all',p['start'])]:
    result[adjustment]=list(client.history('bars',p['symbols'],start+'T00:00:00Z',end,timeframe='1Day',adjustment=adjustment,asof=p['session']))
result['acquired_at']=datetime.now(timezone.utc).isoformat()
print(json.dumps(result,default=str))
'''
    command = [configuration['owner']['python'], '-c', source]
    if configuration['owner'].get('run_as'):
        command = ['sudo', '-n', '-u', configuration['owner']['run_as'], '--', *command]
    raw = owner._run(['ssh', *owner.options, '--', owner.host, shlex.join(command)], input=json.dumps(request)+'\n')
    response = json.loads(raw)
    rows = {}
    for adjustment in ('raw', 'all'):
        if not response[adjustment]:
            raise NotReady('Actual-source monthly bars are not available: ' + adjustment)
        frame = pd.DataFrame(response[adjustment])
        frame['session'] = pd.to_datetime(frame.t, utc=True).dt.tz_convert('America/New_York').dt.tz_localize(None).dt.normalize()
        rows[adjustment] = frame
    frames = {}
    for symbol in TICKERS:
        raw_frame = rows['raw'].loc[rows['raw'].symbol == symbol].set_index('session')
        adjusted = rows['all'].loc[rows['all'].symbol == symbol].set_index('session')
        # Earlier raw fields are supplied by the immutable baseline in the handler.
        r, a = raw_frame.reindex(adjusted.index), adjusted
        ratio = a.c / r.c
        frame = pd.DataFrame(dict(close=a.c, open=r.o*ratio, volume=r.v/ratio,
            raw_close=r.c, raw_open=r.o, raw_volume=r.v, adjust_ratio=ratio,
            source='ALPACA:iex', raw_received_at=r.received_at,
            adjusted_received_at=a.received_at))
        # Full adjusted close revisions are retained separately for version checks.
        frames[symbol] = frame.reset_index().assign(session=lambda x:x.session.dt.strftime('%Y-%m-%d')).astype(object).where(lambda x: x.notna(), None).to_dict('records')
    from urllib.parse import urlencode
    query = urlencode(dict(period1=int(start.tz_localize('America/New_York').timestamp()),
        period2=int((pd.Timestamp(session)+pd.Timedelta(days=1)).tz_localize('America/New_York').timestamp()), interval='1d'))
    url = 'https://query1.finance.yahoo.com/v8/finance/chart/%5ESP500TR?' + query
    provider = YahooSP500TRProvider()
    status, benchmark = provider.transport(url, provider.timeout)
    if status != 200:
        raise NotReady('Total-return benchmark is unavailable')
    chart = benchmark['chart']['result'][0]
    received = datetime.now(timezone.utc).isoformat()
    frames['^SP500TR'] = pd.DataFrame(dict(session=pd.to_datetime(chart['timestamp'],unit='s',utc=True).tz_convert('America/New_York').tz_localize(None).strftime('%Y-%m-%d'),
        close=chart['indicators']['quote'][0]['close'], received_at=received)).astype(object).where(lambda x: x.notna(), None).to_dict('records')
    return dict(frames=frames, acquired_at=received, broker_response=response, benchmark_response=benchmark)
