"""Offline, version-pinned reads of prepared CSMAR and USD-M partitions."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re

from .history import fact, merge, save


def _verified_bytes(path, digest):
    content = path.read_bytes()
    if sha256(content).hexdigest() != digest:
        raise ValueError(f'partition digest mismatch: {path.name}')
    return content


def _table(path, digest, columns, filters=None):
    import pyarrow.parquet as pq
    content = _verified_bytes(path, digest)
    return pq.read_table(BytesIO(content), columns=columns, filters=filters)


def _ms(dt):
    return (dt - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(milliseconds=1)


def _stock(root, version, assets, months):
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf8'))
    if manifest['schema'] != 'P5_R03_CSMAR_PRIVATE_V1' or manifest['bars_sha256'] != version:
        raise ValueError('wrong CSMAR edition')
    if not set(assets) <= set(manifest['symbols']):
        raise ValueError('unknown security')
    fields = dict(close='raw_close', status='trade_status', adj_close='adj_close', volume='volume',
                  amount='amount', is_st='is_st', open='raw_open', high='raw_high', low='raw_low')
    meta = dict(source='csmar', version=version, fields=list(fields), zone='Asia/Shanghai',
                basis=manifest['price_semantics'], price='raw CNY/share', volume='shares', amount='CNY',
                calendar='observed dates only; 15:00 local date label', frequency='day',
                identity='exchange-qualified code within snapshot only', availability='unknown')
    table = _table(root / 'bars.parquet', version, ['date', 'symbol', *fields.values()],
                   [('symbol', 'in', assets)])
    facts = []
    for row in table.to_pylist():
        day = row['date']
        if day.strftime('%Y-%m') in months:
            t = _ms(day.replace(hour=15, tzinfo=timezone(timedelta(hours=8))))
            facts.extend(fact(row['symbol'], t, f, row[k], partition='bars.parquet')
                         for f, k in fields.items())
    return dict(meta=meta, facts=facts)


OI = ('open_interest', 'open_interest_notional')
OI_UNITS = dict(zip(OI, ('BASE_ASSET', 'USDT')))


def _interest(root, part, key, asset, start, end):
    columns = ['symbol', 'observation_time', 'available_at', *OI, 'unit', 'notional_unit', 'source']
    table = _table(root / part['path'], part['sha256'], columns)
    seen = set()
    for row in table.to_pylist():
        t = _ms(row['observation_time'])
        at = _ms(row['available_at']) if row['available_at'] is not None else None
        if (row['symbol'] != asset or row['source'] != 'BINANCE_VISION_USDM_METRICS'
                or (row['unit'], row['notional_unit']) != tuple(OI_UNITS.values())
                or not start <= row['observation_time'] < end or t in seen or (at is not None and at < t)):
            raise ValueError('invalid OI observation identity or time')
        seen.add(t)
        for field in OI:
            check_interest(row[field], t, at)
            yield fact(asset, t, field, row[field], at, partition=key)


def check_interest(value, time, available_at):
    from math import isfinite
    if available_at is not None and (type(available_at) is not int or available_at < time):
        raise ValueError('invalid OI availability')
    if value is not None and (isinstance(value, bool) or not isfinite(float(value)) or float(value) < 0):
        raise ValueError('invalid OI value')


def _linear(root, version, assets, months):
    manifest = json.loads((root / 'versions' / (version + '.json')).read_text(encoding='utf8'))
    identity = manifest['source_identity']
    if manifest['version_id'] != version or identity['provider'] != 'BINANCE_USDM_PUBLIC_MAINNET':
        raise ValueError('wrong USD-M edition')
    streams = {'bars_1h': ['open', 'high', 'low', 'close', 'volume', 'quote_volume'],
               'funding': ['funding_rate', 'mark_price', 'rate_type']}
    meta = dict(source='usdm', version=version, fields=sum(streams.values(), []) + ['session'],
                zone='UTC', basis=identity, contracts={}, availability='receipt only; historical unknown')
    if any('/open_interest/' in k for k in manifest['partitions']):
        meta['fields'].extend(OI)
        meta['units'] = OI_UNITS
        meta['availability'] = 'OI: recorded available_at only; other historical unknown'
    facts = []
    for asset in assets:
        contract = manifest['symbols'][asset]['contract']
        if contract is not None:
            meta['contracts'][asset] = {k: contract[k] for k in ('baseAsset', 'quoteAsset', 'contractType')}
        for month in sorted(set(months)):
            start = datetime.fromisoformat(month + '-01T00:00:00+00:00')
            end = (start + timedelta(days=32)).replace(day=1)
            oi = f'{asset}/open_interest/{month}'
            if oi in manifest['partitions']:
                facts.extend(_interest(root, manifest['partitions'][oi], oi, asset, start, end))
                if not any(f'{asset}/{s}/{month}' in manifest['partitions'] for s in streams):
                    continue
            if contract is None:
                raise ValueError('missing contract for bars or funding')
            for stream, fields in streams.items():
                key = f'{asset}/{stream}/{month}'
                part = manifest['partitions'][key]
                bars = stream == 'bars_1h'
                times = ['open_time', 'close_time'] if bars else ['funding_time']
                table = _table(root / part['path'], part['sha256'], fields + times)
                if bars:
                    facts.extend(fact(asset, t, 'session', 'open', partition=key)
                                 for t in range(_ms(start) + 3599999, _ms(end), 3600000))
                for row in table.to_pylist():
                    t = _ms(row[times[-1]])
                    if bars and t != _ms(row['open_time']) + 3599999:
                        raise ValueError('invalid hourly bar')
                    facts.extend(fact(asset, t, f, row[f], partition=key) for f in fields)
    return dict(meta=meta, facts=facts)


def read(root, source, version, assets, months, *, _reuse=None):
    if not re.fullmatch('[0-9a-f]{64}', version) or not assets or not months or not all(
            re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', m) for m in months):
        raise ValueError('expected fixed digest, assets and YYYY-MM partitions')
    if (Path(root) / 'editions' / (version + '.json')).is_file():
        from .updates import published
        return merge(published(Path(root), source, version, assets, months, _reuse=_reuse))
    reader = {'csmar': _stock, 'usdm': _linear}[source]
    return merge(reader(Path(root), version, assets, months))


def import_slice(output, root, source, version, assets, months):
    if not root:
        raise ValueError('expected data root')
    snapshot = read(root, source, version, assets, months)
    save(output, snapshot)
    return dict(meta=snapshot['meta'], facts=len(snapshot['facts']))
