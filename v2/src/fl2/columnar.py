"""Immutable wide Parquet editions in a dedicated store. Keys and time units belong to the adapter."""
import json
from hashlib import file_digest, sha256
from pathlib import Path
from contextlib import contextmanager
from shutil import rmtree

from .partitions import _verified_bytes
from .updates import _encode, _manifest, _put, _table, _writer


def _partition(root, digest, columns=None):
    path = root / 'objects' / (digest + '.parquet')
    if columns is not None:
        return _table(path, digest, columns)
    from io import BytesIO
    import pyarrow.parquet as pq
    with pq.ParquetFile(BytesIO(_verified_bytes(path, digest))) as file:
        return file.read()


def read(root, source, version, start, end, columns=None):
    """Yield projected tables in the half-open event range at one pinned edition."""
    import pyarrow.compute as pc
    root = Path(root)
    data = _manifest(root, source, version)
    time, width = data['keys'][0], data['width']
    names = None if columns is None else list(dict.fromkeys([time, *columns]))
    for part in sorted(map(int, data['parts'])):
        if part * width < end and (part + 1) * width > start:
            table = _partition(root, data['parts'][str(part)], names)
            table = table.filter(pc.and_(pc.greater_equal(table[time], start), pc.less(table[time], end)))
            if table.num_rows:
                yield table if columns is None else table.select(columns)


def _stage(file, directory, keys, width, limit):
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc
    counts = {}
    for batch in file.iter_batches(batch_size=65536, use_threads=False):
        if any(batch[k].null_count for k in keys):
            raise ValueError('null business key')
        for column in batch.columns:
            if pa.types.is_floating(column.type) and pc.any(pc.invert(pc.is_finite(column))).as_py():
                raise ValueError('non-finite value; represent missing values with Arrow null')
        bins = batch[keys[0]].to_numpy() // width
        order = np.argsort(bins, kind='stable')
        batch = batch.take(order)
        parts, sizes = np.unique(bins, return_counts=True)
        offset = 0
        for part, size in zip(parts, sizes):
            name = str(part)
            counts[name] = counts.get(name, 0) + int(size)
            if counts[name] > limit:
                raise ValueError('reduce partition width')
            with (directory / name).open('ab') as out, pa.ipc.new_stream(out, batch.schema) as writer:
                writer.write_batch(batch.slice(offset, int(size)))
            offset += int(size)
    return counts.keys()


def _merge(path, old, keys, limit):
    import pyarrow as pa
    import pyarrow.compute as pc
    chunks = []
    with path.open('rb') as file:
        size = path.stat().st_size
        while file.tell() < size:
            chunks.append(pa.ipc.open_stream(file).read_all())
    path.unlink()
    order = [(key, 'ascending') for key in keys]
    def collapse(table, check):
        if table.num_rows == 1:
            return table
        table = table.sort_by(order)
        same = pa.repeat(True, table.num_rows - 1)
        for key in keys:
            same = pc.and_(same, pc.equal(table[key][:-1], table[key][1:]))
        duplicates = pc.indices_nonzero(same)
        if check and len(duplicates) and not table.take(duplicates).equals(table.take(pc.add(duplicates, 1))):
            raise ValueError('conflicting rows for one key in input')
        return table.filter(pa.concat_arrays([pc.invert(same).combine_chunks(), pa.array([True])]))
    incoming = collapse(pa.concat_tables(chunks), True)
    # Arrow's stable sort keeps the incoming revision last for each key.
    result = incoming if old is None else collapse(pa.concat_tables([old, incoming]), False)
    if result.num_rows > limit:
        raise ValueError('reduce partition width')
    return result


@contextmanager
def _scratch(root):
    # The store writer is exclusive; a terminated importer can leave a full dump here.
    directory = root / '.columnar-stage'
    if directory.exists():
        rmtree(directory)
    directory.mkdir()
    try:
        yield directory
    finally:
        rmtree(directory)


def _units(schema):
    """Schema-level unit:<column> declarations; field metadata is already in the schema hash."""
    return {key.hex():value.hex() for key,value in (schema.metadata or {}).items()
            if key.startswith(b'unit:')}


def _check_units(root, data, units):
    if 'units' in data:
        if data['units'] != units:
            raise ValueError('changed columnar units')
        return
    # Legacy editions did not bind schema metadata and can contain mixed partitions.
    import pyarrow.parquet as pq
    for digest in data['parts'].values():
        schema = pq.read_schema(root / 'objects' / (digest + '.parquet'))
        if _units(schema) != units:
            raise ValueError('changed columnar units')


def publish(root, source, parent, path, *, keys, width, acquired_at, limit=250000, expected_sha256=None):
    """Upsert a local file. First key is integer event time; width uses its units.

    Acquisition time may be unknown and does not establish market availability.
    Content-equivalent imports retain the edition and its original provenance.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq
    if not keys or type(width) is not int or width <= 0 or (acquired_at is not None and type(acquired_at) is not int):
        raise ValueError('expected event keys, positive width and integer acquisition time')
    with _writer(root) as root, Path(path).open('rb') as raw, _scratch(root) as directory:
        pointer = root / 'current.json'
        current = json.loads(pointer.read_bytes()) if pointer.exists() else None
        digest = file_digest(raw, 'sha256').hexdigest()
        if expected_sha256 is not None and digest != expected_sha256:
            raise ValueError('original digest mismatch')
        raw.seek(0)
        file = pq.ParquetFile(raw)
        units = _units(file.schema_arrow)
        schema = file.schema_arrow.remove_metadata()
        if not pa.types.is_signed_integer(schema.field(keys[0]).type):
            raise ValueError('expected integer event time')
        spec = dict(source=source, keys=list(keys), width=width, schema=sha256(schema.serialize()).hexdigest())
        data = dict(spec, parts={})
        if current:
            data = _manifest(root, source, current['version'])
            if any(data[k] != v for k, v in spec.items()):
                raise ValueError('changed columnar schema')
            if digest == data['input'] and parent in (data['parent'], current['version']):
                return current['version']
            if parent != current['version']:
                raise ValueError('stale import')
        elif parent is not None:
            raise ValueError('stale parent')
        if current:
            _check_units(root, data, units)
        data['units'] = units
        changed = False
        for name in _stage(file, directory, keys, width, limit):
            previous = data['parts'].get(name)
            old = _partition(root, previous) if previous else None
            table = _merge(directory / name, old, keys, limit)
            if old is not None and table.equals(old):
                continue
            sink = pa.BufferOutputStream()
            pq.write_table(table, sink, compression='zstd')
            content = sink.getvalue().to_pybytes()
            key = sha256(content).hexdigest()
            _put(root / 'objects' / (key + '.parquet'), content)
            data['parts'][name] = key
            changed = True
        if not changed:
            if parent is None:
                raise ValueError('empty initial edition')
            return parent
        if current and data['acquired_at'] is not None and (acquired_at is None or acquired_at < data['acquired_at']):
            raise ValueError('stale import')
        payload = _encode(dict(data, parent=parent, input=digest, acquired_at=acquired_at))
        version = sha256(payload).hexdigest()
        _put(root / 'editions' / (version + '.json'), payload)
        _put(pointer, _encode(dict(version=version)))
        return version
