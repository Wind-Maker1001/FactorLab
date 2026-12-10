from __future__ import annotations
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq
from factorlab.data.csmar.native import rows, sheets, SafeXML, NS

FIELDS = ['open', 'high', 'low', 'close', 'volume', 'amount', 'pre_close', 'return', 'turnover']


EXTRA = ['limit_up', 'limit_down', 'limit_status', 'post_volume', 'post_amount']


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def dump(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def strings(book):
    """Stream the large CNSP string table using the existing native XML guard."""
    result = []
    if 'xl/sharedStrings.xml' not in book.namelist():
        return result
    with book.open('xl/sharedStrings.xml') as stream:
        root = None
        for event, node in ET.iterparse(SafeXML(stream), events=('start', 'end')):
            if root is None:
                root = node
            if event == 'end' and node.tag == NS + 'si':
                result.append(''.join(t.text or '' for t in node.iter(NS + 't')))
                node.clear()
                root.clear()
    return result


def workbook_rows(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        shared = strings(book)
        for sheet, member in sheets(book).items():
            for number, values in rows(book, member, shared):
                yield sheet, number, values


def validate_keys(frame, source):
    if frame.index.has_duplicates:
        raise ValueError(source + ' duplicate security/date keys')
    if frame.index.get_level_values('date').isna().any():
        raise ValueError(source + ' missing date')


def comparable(left, right, field):
    if left == right or {left, right} != {'CSMAR', 'CNRDS'}:
        return False
    return field in FIELDS[:6]


def exact_decimal(value):
    if value is None or pd.isna(value) or value in {'', '-', '--'}:
        return None
    result = Decimal(str(value))
    return result if result.is_finite() else None


def classify(left, right, field, a, b, *, present_a=True, present_b=True):
    if not present_a or not present_b:
        return 'SOURCE_MISSING'
    if exact_decimal(a) is None or exact_decimal(b) is None:
        return 'INSUFFICIENT_EVIDENCE'
    if not comparable(left, right, field):
        return 'SEMANTICALLY_INCOMPARABLE'
    return 'MATCHED' if exact_decimal(a) == exact_decimal(b) else 'MISMATCH'


def filled_execution(filling, volume):
    return exact_decimal(filling) != Decimal(0) and exact_decimal(volume) not in {None, Decimal(0)}


class BQReader:
    def __init__(self, path, category, manifest):
        self.archive = zipfile.ZipFile(path)
        self.category = category
        self.manifest = manifest
        self.names = self.archive.namelist()
        self.schemas = {}

    def read(self, table, start, end, columns=None):
        if table not in self.schemas:
            name = f'{self.category}/{table}/schema.json'
            raw = self.archive.read(name)
            schema = json.loads(raw)
            if schema['datasource_id'] != table:
                raise ValueError('BigQuant source/table mismatch')
            self.schemas[table] = schema
            self.manifest.append(dict(source='BigQuant', archive=self.category + '.zip', member=name, sha256=digest(raw)))
        frames = []
        for name in self.names:
            if not name.startswith(f'{self.category}/{table}/') or not name.endswith('.parquet'):
                continue
            receipt_name = name + '.receipt.json'
            receipt_raw = self.archive.read(receipt_name)
            receipt = json.loads(receipt_raw)
            if receipt.get('window_end', '9999')[:10] < start or receipt.get('window_start', '0000')[:10] > end:
                continue
            raw = self.archive.read(name)
            actual = digest(raw)
            if actual != receipt['sha256']:
                raise ValueError('BigQuant receipt identity mismatch: ' + name)
            frame = pq.read_table(pa.BufferReader(raw), columns=columns).to_pandas()
            frame['row'] = np.arange(len(frame)).astype(str)
            frame['member'] = name
            self.manifest.append(dict(source='BigQuant', archive=self.category + '.zip', member=name,
                sha256=actual, receipt_sha256=digest(receipt_raw), physical_rows=len(frame),
                exported_at_utc=receipt['exported_at_utc'], selected_columns=columns))
            if 'date' in frame:
                dates = pd.to_datetime(frame.date)
                if dates.dt.tz is not None or not dates.equals(dates.dt.normalize()):
                    raise ValueError('BigQuant date role/timezone not daily naive midnight')
                frame['date'] = dates.dt.strftime('%Y-%m-%d')
                frame = frame.loc[frame.date.between(start, end)]
            frames.append(frame)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def partition_native(args):
    """Repartition each native checkpoint once, without reopening vendor ZIPs."""
    root = Path(args.private_root)
    for receipt_path in sorted(root.glob('*.json')):
        receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        if receipt.get('source') not in {'CSMAR', 'CNRDS'}:
            continue
        destination = root / 'monthly' / receipt_path.stem
        done = destination / 'complete.json'
        if done.exists():
            continue
        destination.mkdir(parents=True, exist_ok=True)
        writers = {}
        for batch in pq.ParquetFile(receipt_path.with_suffix('.parquet')).iter_batches(batch_size=20000):
            frame = batch.to_pandas()
            for month, selected in frame.groupby(frame.date.str[:7], sort=False):
                table = pa.Table.from_pandas(selected, schema=batch.schema, preserve_index=False)
                if month not in writers:
                    writers[month] = pq.ParquetWriter(destination / (month+'.parquet'), table.schema, compression='zstd')
                writers[month].write_table(table)
        for writer in writers.values():
            writer.close()
        dump(done, dict(source_sha256=receipt['sha256'], months=sorted(writers), rows=receipt['selected_rows']))
        print('partitioned ' + receipt_path.stem, flush=True)


def native_frame(private_root, source, start, end, manifest):
    frames = []
    for receipt_path in sorted(Path(private_root).glob(source + '-*.json')):
        receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        partition_root = Path(private_root) / 'monthly' / receipt_path.stem
        if (partition_root / 'complete.json').exists():
            path = partition_root / (start[:7] + '.parquet')
            if not path.exists():
                continue
        else:
            path = receipt_path.with_suffix('.parquet')
        dataset = ds.dataset(path)
        table = dataset.to_table(filter=(ds.field('date') >= start) & (ds.field('date') <= end),
            columns=['date', 'code', 'symbol', 'sheet', 'row', *FIELDS, 'filling', 'trade_code', 'name',
                     *(f for f in EXTRA if f in dataset.schema.names)])
        if table.num_rows:
            frame = table.to_pandas()
            frame[FIELDS] = frame[FIELDS].replace({'': None, '-': None, '--': None})
            frame['member'] = receipt['archive'] + '/' + receipt['member']
            frame['evidence_id'] = receipt['sha256']
            frames.append(frame)
            manifest[receipt_path.name] = {k: v for k, v in receipt.items() if k not in {'archive_mtime_ns', 'dictionary_text', 'parquet'}}
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=['date', 'symbol', 'code', *FIELDS, 'filling', 'trade_code', 'name', 'member', 'sheet', 'row'])
