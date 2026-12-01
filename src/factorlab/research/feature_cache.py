"""Version-bound market features with causal overlap recomputation."""
from __future__ import annotations

from collections import Counter
import hashlib
import io
import json
import os
from pathlib import Path
import uuid

import pandas as pd

from factorlab.data.publication import publication_lock
from factorlab.dataset.identity import check_identity, json_hash, seal

PROTOCOL = 'RESEARCH_MARKET_FEATURES_V1'


def _digest(frame):
    schema = [(str(c), str(t)) for c, t in frame.dtypes.items()]
    rows = pd.util.hash_pandas_object(frame, index=True).to_numpy(dtype='<u8')
    return hashlib.sha256(bytes.fromhex(json_hash(schema)) + rows.tobytes()).hexdigest()


def _publish_json(path, value):
    temporary = path.with_name('.' + path.name + '-' + uuid.uuid4().hex)
    with temporary.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, sort_keys=True, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


class FeatureCache:
    """Persistent cache for explicitly versioned, account-independent inputs.

    ``context`` binds frequency, calendar, source/price basis and availability
    policy. A session fingerprints only its consumed in-memory panel, once;
    it never scans the source warehouse. Kernel versions belong in ``name``.
    """

    def __init__(self, root, *, dataset_version, context):
        if not dataset_version or not context:
            raise ValueError('explicit dataset version and source context required')
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.dataset_version = dataset_version
        self.context = json.loads(json.dumps(context, sort_keys=True, allow_nan=False))
        self.stats = Counter()
        self.events = []

    def session(self, inputs):
        return FeatureSession(inputs, self)


class FeatureSession:
    """One immutable calculation scope; returned frames are caller-owned."""

    def __init__(self, inputs, cache=None):
        inputs = {name: frame.copy() for name, frame in inputs.items()}
        # Pandas lazily initializes index lookup engines; sessions own them so
        # concurrent callers never initialize the same engine concurrently.
        for frame in inputs.values():
            frame.index = pd.DatetimeIndex(frame.index.array.copy(), name=frame.index.name,
                                           freq=frame.index.freq)
        first = next(iter(inputs.values()))
        if (first.empty or not isinstance(first.index, pd.DatetimeIndex)
                or not first.index.is_unique or not first.index.is_monotonic_increasing):
            raise ValueError('feature inputs require nonempty ordered unique timestamps')
        for frame in inputs.values():
            if not frame.index.equals(first.index) or not frame.columns.equals(first.columns):
                raise ValueError('feature inputs must share calendar and ordered assets')
        self.inputs = inputs
        self.index = first.index.copy()
        self.columns = first.columns.copy()
        self.cache = cache
        self._values = {}
        self._months = self.index.strftime('%Y-%m')
        self._blocks = [
            dict(month=month, first=self.index[self._months == month][0].isoformat(),
                 last=self.index[self._months == month][-1].isoformat(),
                 inputs={name: _digest(frame.loc[self._months == month])
                         for name, frame in self.inputs.items()})
            for month in dict.fromkeys(self._months)
        ] if cache is not None else []

    def get(self, name, parameters, compute, *, lookback):
        """Compute a trusted causal kernel using ``lookback`` prior observations.

        The kernel receives aligned inputs including warmup. It must not fit
        full-sample statistics, use future labels, or read mutable account state.
        ``None`` lookback explicitly requests full-history recomputation.
        """
        definition = dict(protocol=PROTOCOL, name=name, parameters=parameters,
                          lookback=lookback)
        local_key = json_hash(definition)
        if local_key in self._values:
            if self.cache:
                self.cache.stats['memory_hits'] += 1
            return self._values[local_key].copy()
        if self.cache is None:
            result = compute(self.inputs)
        else:
            result = self._persistent(definition, compute)
        self._values[local_key] = result.copy()
        return result.copy()

    def _persistent(self, definition, compute):
        cache = self.cache
        family = dict(definition=definition, context=cache.context,
                      assets=list(self.columns), timezone=str(self.index.tz),
                      input_fields=list(self.inputs))
        family_key = json_hash(family)
        binding = dict(**family, dataset_version=cache.dataset_version,
                       blocks=self._blocks)
        key = json_hash(binding)
        directory = cache.root / family_key
        directory.mkdir(exist_ok=True)
        receipt_path = directory / (key + '.json')
        # A family lock coalesces cold writers and protects the incremental head.
        with publication_lock(cache.root, family_key):
            if receipt_path.exists():
                receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
                check_identity(receipt)
                if receipt['binding'] != binding:
                    raise ValueError('feature cache binding mismatch')
                result = self._read(directory, receipt)
                if not result.index.equals(self.index):
                    raise ValueError('feature cache calendar mismatch')
                result.index = self.index.copy()
                cache.stats['disk_hits'] += 1
                cache.events.append(dict(name=definition['name'], reason='EXACT_HIT', rows=0))
                return result
            previous = None
            head = directory / 'head.json'
            if head.exists():
                pointer = json.loads(head.read_text(encoding='utf-8'))
                previous = json.loads((directory / (pointer['key'] + '.json')).read_text(encoding='utf-8'))
                check_identity(previous)
            prefix, start, reason = self._reuse(directory, previous, definition['lookback'])
            boundary = len(prefix)
            computed_rows = 0
            if boundary == len(self.index):
                result = prefix
            else:
                subset = {name: frame.iloc[start:] for name, frame in self.inputs.items()}
                computed = compute(subset)
                if not computed.index.equals(self.index[start:]):
                    raise ValueError('feature kernel changed calendar identity')
                computed_rows = len(computed)
                result = pd.concat([prefix, computed.loc[self.index[boundary:]]]) if boundary else computed
            partitions, pending = [], []
            written_bytes = 0
            old_parts = {part['month']: part for part in previous.get('partitions', [])} if previous else {}
            for month in dict.fromkeys(self._months):
                selected = self._months == month
                stop = self.index.searchsorted(self.index[selected][-1], side='right')
                if stop <= boundary and month in old_parts:
                    cache.stats['reused_partitions'] += 1
                    partitions.append(old_parts[month])
                else:
                    pending.append((month, result.loc[selected]))
            if pending:
                import pyarrow as pa
                import pyarrow.parquet as pq
                buffer = io.BytesIO()
                table = pa.Table.from_pandas(result, preserve_index=True)
                with pq.ParquetWriter(buffer, table.schema) as writer:
                    for _, frame in pending:
                        start = result.index.get_loc(frame.index[0])
                        writer.write_table(table.slice(start, len(frame)), row_group_size=len(frame))
                payload = buffer.getvalue()
                digest = hashlib.sha256(payload).hexdigest()
                filename = digest + '.parquet'
                destination = directory / filename
                if not destination.exists():
                    temporary = directory / ('.' + key + '-' + uuid.uuid4().hex)
                    with temporary.open('xb') as stream:
                        stream.write(payload)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(temporary, destination)
                    written_bytes = len(payload)
                    cache.stats['written_partitions'] += len(pending)
                    cache.stats['written_artifacts'] += 1
                for group, (month, frame) in enumerate(pending):
                    partitions.append(dict(month=month, file=filename, sha256=digest,
                                           row_group=group, rows=len(frame),
                                           first=frame.index[0].isoformat(),
                                           last=frame.index[-1].isoformat()))
            receipt = seal(dict(binding=binding, storage_protocol='MONTHLY_FEATURE_PARTITIONS_V2',
                                partitions=partitions,
                                object_columns=[column for column in result.columns
                                                if result[column].dtype == object],
                                reused_rows=boundary, computed_rows=computed_rows, reason=reason))
            _publish_json(receipt_path, receipt)
            _publish_json(head, dict(key=key))
            cache.stats['misses'] += 1
            cache.stats['computed_rows'] += computed_rows
            cache.stats['reused_rows'] += boundary
            cache.stats['written_bytes'] += written_bytes
            cache.events.append(dict(name=definition['name'], reason=reason,
                                     rows=computed_rows, reused_rows=boundary))
            return result

    def _reuse(self, directory, previous, lookback):
        empty = pd.DataFrame(index=self.index[:0], columns=self.columns, dtype=float)
        if previous is None:
            return empty, 0, 'COLD_MISS'
        old = previous['binding']['blocks']
        common = 0
        for before, after in zip(old, self._blocks):
            if before != after:
                break
            common += 1
        if not common:
            return empty, 0, 'INPUT_REVISION' if old else 'COLD_MISS'
        end = pd.Timestamp(self._blocks[common - 1]['last'])
        boundary = self.index.searchsorted(end, side='right')
        # Extending/revising an existing month recomputes that month; no claim
        # of byte-identical prefixes is inferred from a dataset version name.
        old_frame = self._read(directory, previous, end=end)
        prefix = old_frame.reindex(self.index[:boundary])
        start = 0 if lookback is None else max(0, boundary - lookback)
        reason = 'VERIFIED_PARTITION_REUSE' if common == len(old) else 'REVISED_PARTITION_RECOMPUTE'
        return prefix, start, reason

    def _read(self, directory, receipt, *, end=None):
        if 'partitions' in receipt:
            grouped = {}
            for part in receipt['partitions']:
                if end is None or pd.Timestamp(part['first']) <= end:
                    grouped.setdefault((part['file'], part['sha256']), []).append(part)
            frames = []
            for parts in grouped.values():
                if 'row_group' not in parts[0]:
                    frames.extend(self._read(directory, part) for part in parts)
                    continue
                import pyarrow.parquet as pq
                payload = self._payload(directory, parts[0])
                frame = pq.ParquetFile(io.BytesIO(payload)).read_row_groups(
                    [part['row_group'] for part in parts]).to_pandas()
                self.cache.stats['read_partitions'] += len(parts)
                self.cache.stats['decoded_rows'] += len(frame)
                frames.append(frame)
            result = pd.concat(frames)
            return result.astype({column: object for column in receipt.get('object_columns', [])})
        payload = self._payload(directory, receipt)
        result = pd.read_parquet(io.BytesIO(payload))
        self.cache.stats['read_partitions'] += 1
        self.cache.stats['decoded_rows'] += len(result)
        return result

    def _payload(self, directory, receipt):
        filename = receipt['file']
        if Path(filename).name != filename:
            raise ValueError('invalid feature cache artifact path')
        payload = (directory / filename).read_bytes()
        if hashlib.sha256(payload).hexdigest() != receipt['sha256']:
            raise ValueError('feature cache artifact checksum mismatch')
        self.cache.stats['read_bytes'] += len(payload)
        return payload
