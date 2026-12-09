from __future__ import annotations
from decimal import Decimal
from io import BytesIO
import json
import math
from pathlib import Path
import pandas as pd
from factorlab.data.evidence import sha256
from factorlab.data.governance import diagnose_tables



FIELDS = ['raw_open', 'raw_high', 'raw_low', 'raw_close', 'volume', 'amount']


def boundaries(dates):
    dates = pd.DatetimeIndex(dates)
    return {str(year): {'count': len(part), 'first': str(part.min().date()) if len(part) else None,
                       'last': str(part.max().date()) if len(part) else None}
            for year in sorted(dates.year.unique()) for part in [dates[dates.year == year]]}


def exact_differences(left, right):
    """Public deltas locate defects without publishing either private price series."""
    conflicts = diagnose_tables(left, right, source=left.metadata.source_id,
        version=left.metadata.data_version, other_source=right.metadata.source_id,
        other_version=right.metadata.data_version, fields=FIELDS)
    public, private = [], []
    for conflict in conflicts:
        x, y = conflict['left']['value'], conflict['right']['value']
        row = {'date': str(pd.Timestamp(conflict['key'][0]).date()),
               'field': conflict['field'], 'type': conflict['type']}
        if pd.notna(x) and pd.notna(y) and math.isfinite(x) and math.isfinite(y):
            delta = Decimal.from_float(float(y)) - Decimal.from_float(float(x))
            row.update(right_minus_left_exact=str(delta),
                       absolute_delta=float(abs(delta)),
                       ulps_at_left=float(abs(delta) / Decimal.from_float(math.ulp(float(x)))))
        public.append(row)
        private.append(dict(row, left=repr(x), right=repr(y)))
    return public, private


def archive_table(archive, table, *, start, end, symbol, date_column='date', snapshot=False):
    """Read only overlapping partitions, bind selected payloads and receipt claims."""
    pieces, bindings = [], []
    for name in sorted(archive.namelist()):
        if not name.startswith(table + '/') or not name.endswith('.parquet'):
            continue
        if not snapshot:
            lo, hi = Path(name).stem.split('_')
            if pd.Timestamp(lo) > pd.Timestamp(end) or pd.Timestamp(hi) < pd.Timestamp(start):
                continue
        payload = archive.read(name)
        receipt_bytes = archive.read(name + '.receipt.json')
        receipt = json.loads(receipt_bytes)
        frame = pd.read_parquet(BytesIO(payload))
        if symbol:
            frame = frame.loc[frame.instrument.eq(symbol)].copy()
        frame['_member'] = name
        frame['_row'] = frame.index
        if not snapshot:
            frame = frame.loc[pd.to_datetime(frame[date_column]).between(start, end)]
        pieces.append(frame)
        bindings.append({'member': name, 'sha256': sha256(payload),
                         'receipt_sha256': sha256(receipt_bytes),
                         'exported_at_utc': receipt['exported_at_utc'],
                         'receipt_payload_hash_matches': receipt['sha256'] == sha256(payload)})
    schema = archive.read(table + '/schema.json')
    binding = {'members': bindings, 'schema_sha256': sha256(schema)}
    return pd.concat(pieces, ignore_index=True), binding


def raw_eligibility(sources, *, required_factors, required_sources):
    required = set(required_factors)
    for source in sources.values():
        if any(source['checks'][k]['status'] != 'PASS'
               for k in ('coverage', 'duplicates', 'missing', 'ohlc', 'anomalies')):
            return 'FAIL'
        factors = {f['definition']['factor_id']: f for f in source['factors']}
        if not required.issubset(factors):
            return 'UNKNOWN'
        if any(factors[k]['status'] != 'PASS' or factors[k]['denominator'] == 0
               or factors[k]['valid_samples'] != factors[k]['denominator'] for k in required):
            return 'FAIL'
    return 'PASS' if len(sources) == required_sources else 'UNKNOWN'
