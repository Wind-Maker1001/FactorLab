from __future__ import annotations
from collections import Counter
import csv
from decimal import Decimal
from io import BytesIO
import json
import subprocess
import openpyxl
import pandas as pd

RESTRICTIONS = ['NO LIVE MONEY', 'PIT_UNVERIFIED', 'HFQ_UNVERIFIED',
                'FORMAL_ADMISSION_BLOCKED']


STATUSES = {'MATCHED_TERMS', 'SEMANTIC_CONFLICT', 'EVENT_NOT_OBSERVED',
            'HISTORICAL_VERSION_UNKNOWN', 'INSUFFICIENT_EVIDENCE', 'NOT_APPLICABLE'}






def value(item):
    """Represent unknown independently of a reported numeric zero."""
    if item is None or pd.isna(item) or item == '':
        return 'UNKNOWN'
    return str(item)


def compare_cash(left, right):
    """Compare declared CNY-per-old-share terms, allowing binary64 encoding only."""
    if value(left) == 'UNKNOWN' or value(right) == 'UNKNOWN':
        return 'INSUFFICIENT_EVIDENCE'
    return ('MATCHED_TERMS' if abs(Decimal(str(left)) - Decimal(str(right)))
            < Decimal('1e-14') else 'SEMANTIC_CONFLICT')


def compare_announcement(left, right, same_stage):
    """Dates from unestablished announcement stages are not equality candidates."""
    if not same_stage or 'UNKNOWN' in (value(left), value(right)):
        return 'INSUFFICIENT_EVIDENCE'
    return 'MATCHED_TERMS' if str(left) == str(right) else 'SEMANTIC_CONFLICT'


def archive_workbook(path, tar, *, security_code):
    names = subprocess.check_output([str(tar), '-tf', str(path)]).decode('gb18030').splitlines()
    member, = [name for name in names if name.endswith('.xlsx')]
    data = subprocess.check_output([str(tar), '-xOf', str(path), member])
    workbook = openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=True)
    sheet = workbook.active
    rows = sheet.iter_rows(values_only=True)
    columns = next(rows)
    next(rows)  # The source workbook's second row contains Chinese field labels.
    selected = []
    scanned = 0
    progress = Counter()
    for physical_row, row in enumerate(rows, 3):
        scanned += 1
        if str(row[0]).zfill(6) == security_code:
            record = dict(zip(columns, row))
            record['_physical_row'] = physical_row
            selected.append(record)
            progress[value(record.get('ImProgress', record.get('Altprog', record.get('Seoprog'))))] += 1
    workbook.close()
    return selected, {'archive': path.name, 'member': member, 'columns': list(columns),
                      'physical_data_rows_streamed': scanned,
                      'target_security_rows_all_dates': len(selected),
                      'target_progress_all_dates': dict(progress),
                      'hash_policy': 'LOCAL_ARCHIVE_READ; NO_INHERITED_PAYLOAD_HASH_AVAILABLE'}


def write_csv(path, rows):
    columns = list(dict.fromkeys(key for row in rows for key in row))
    with path.open('x', encoding='utf-8', newline='') as out:
        writer = csv.DictWriter(out, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def summarize(output, baseline, metrics, provenance, *, names, sources, scope):
    matrices = {}
    for name in names:
        with (output / name).open(encoding='utf-8-sig', newline='') as stream:
            matrices[name] = list(csv.DictReader(stream))
    gaps = []
    for name, rows in matrices.items():
        for i, row in enumerate(rows, 2):
            if row['comparison_status'] not in STATUSES:
                raise ValueError(f'Unknown comparison status in {name}:{i}')
            if row['comparison_status'] != 'MATCHED_TERMS' and row['comparison_status'] != 'NOT_APPLICABLE':
                gaps.append(dict(source=row['source'], subject=row.get('subject', row.get('event_type')),
                    comparison_status=row['comparison_status'], evidence=f'{name}:{i}',
                    affected_capability='Historical signals/execution or full total return; not a ban on bounded retrospective arithmetic',
                    minimum_evidence=row.get('minimum_evidence') or
                        'Target event implementation/correction index, vendor stage/availability/version contract; do not infer absence from this export'))
    write_csv(output / 'minimum-evidence.csv', gaps)
    metrics['matrix_rows'] = {name: len(rows) for name, rows in matrices.items()}
    metrics['comparison_status_counts'] = dict(Counter(row['comparison_status'] for rows in matrices.values() for row in rows))
    result = dict(baseline_sha=baseline, sources=list(sources), scope=scope, metrics=metrics,
        gaps=gaps, artifacts=list(names) + ['minimum-evidence.csv', 'summary.json'],
        status='PARTIAL_SEMANTICS_AUDITED', restrictions=RESTRICTIONS, provenance=provenance)
    with (output / 'summary.json').open('x', encoding='utf-8') as out:
        json.dump(result, out, ensure_ascii=False, indent=2, default=str)
        out.write('\n')
