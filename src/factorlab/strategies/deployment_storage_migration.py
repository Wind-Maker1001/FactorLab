"""Resumable offline copy migration for deployment receipt storage."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import shutil


from .deployment_receipts import create_state_blocks, decode_receipt, encode_receipt, receipt_node


def verify_receipts(source, destination):
    """Verify ordered row identities and exact canonical typed receipt contents."""
    original = source.execute('SELECT rowid,instance_id,version,watermark,input_identity,result '
                              'FROM instance_decisions ORDER BY rowid')
    migrated = destination.execute('SELECT rowid,instance_id,version,watermark,input_identity,result '
                                   'FROM instance_decisions ORDER BY rowid')
    for name, sql in source.execute("SELECT name,sql FROM sqlite_master WHERE type='table' "
                                    "AND name NOT LIKE 'sqlite_%' AND name NOT IN "
                                    "('instance_decisions','instance_state_blocks','receipt_storage_migration')"):
        identifier = '"' + name.replace('"', '""') + '"'
        order = '' if 'WITHOUT ROWID' in sql.upper() else ' ORDER BY rowid'
        left = source.execute('SELECT * FROM ' + identifier + order)
        right = destination.execute('SELECT * FROM ' + identifier + order)
        for before, after in zip(left, right, strict=True):
            if before != after:
                raise ValueError('migration changed deployment metadata: ' + name)
    count = 0
    for before, after in zip(original, migrated, strict=True):
        if before[:5] != after[:5]:
            raise ValueError('migration changed decision row identity')
        expected = json.dumps(receipt_node(source, before[5]), sort_keys=True,
                              separators=(',', ':'), allow_nan=False)
        actual = json.dumps(receipt_node(destination, after[5]), sort_keys=True,
                            separators=(',', ':'), allow_nan=False)
        if actual != expected:
            raise ValueError('migration changed decision receipt content')
        count += 1
    return count


def migrate(source, destination, *, batch_size=64):
    """Leave source untouched; resume the private .migrating database after interruption."""
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination or batch_size <= 0:
        raise ValueError('migration requires distinct paths and a positive batch size')
    working = destination.with_name(destination.name + '.migrating')
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as original:
        original.execute('BEGIN')
        if destination.exists():
            with closing(sqlite3.connect(destination.as_uri() + '?mode=ro', uri=True)) as complete:
                return verify_receipts(original, complete)
        required = source.stat().st_size * (1 if working.exists() else 2)
        if shutil.disk_usage(destination.parent).free < required:
            raise OSError('insufficient space for deployment migration and compaction')
        working.touch(mode=0o600, exist_ok=True)
        with closing(sqlite3.connect(working)) as db:
            db.execute('PRAGMA cache_size=-16384')
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='receipt_storage_migration'").fetchone():
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
                    # A completed backup may precede its progress marker after interruption.
                    verify_receipts(original, db)
                else:
                    original.backup(db)
                with db:
                    create_state_blocks(db)
                    db.execute('CREATE TABLE receipt_storage_migration ('
                               'id INTEGER PRIMARY KEY CHECK(id=1), source TEXT NOT NULL, cursor INTEGER NOT NULL)')
                    db.execute('INSERT INTO receipt_storage_migration VALUES(1,?,0)', (str(source),))
            saved_source, cursor = db.execute('SELECT source,cursor FROM receipt_storage_migration').fetchone()
            if saved_source != str(source):
                raise ValueError('migration source differs from saved progress')
            # A full comparison before publication also detects an edited/replaced source.
            while True:
                rows = db.execute('SELECT rowid,result FROM instance_decisions '
                                  'WHERE rowid>? ORDER BY rowid LIMIT ?', (cursor, batch_size)).fetchall()
                if not rows:
                    break
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    for position, text in rows:
                        receipt = decode_receipt(db, text)
                        db.execute('UPDATE instance_decisions SET result=? WHERE rowid=?',
                                   (encode_receipt(db, receipt), position))
                    cursor = rows[-1][0]
                    db.execute('UPDATE receipt_storage_migration SET cursor=?', (cursor,))
            count = verify_receipts(original, db)
            db.execute('VACUUM')
            # SQLite compaction must not invalidate rowid-based recovery cursors.
            verify_receipts(original, db)
            if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise ValueError('migrated deployment integrity check failed')
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            db.execute('PRAGMA journal_mode=DELETE')
        with working.open('r+b') as stream:
            os.fsync(stream.fileno())
        working.replace(destination)
        return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--batch-size', type=int, default=64)
    args = parser.parse_args()
    print(json.dumps(dict(verified_receipts=migrate(args.source, args.destination,
                                                   batch_size=args.batch_size))))


if __name__ == '__main__':
    main()
