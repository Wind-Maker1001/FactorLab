"""Offline receipt migration preserves original files and resumable batches."""
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from factorlab.strategies import deployment_storage_migration as migration
from factorlab.strategies.deployment_receipts import decode_receipt
from factorlab.trading.storage import dumps


def source_database(path):
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE instance_decisions(instance_id,version,watermark,input_identity,result, '
                   'PRIMARY KEY(instance_id,version,watermark))')
        db.execute('CREATE TABLE metadata(value)')
        db.execute('INSERT INTO metadata VALUES(?)', ('unchanged',))
        for position in (1, 3, 9):
            receipt = dict(event_id=str(position), decision=dict(state=dict(bars='repeated ' * 2000)))
            db.execute('INSERT INTO instance_decisions(rowid,instance_id,version,watermark,input_identity,result) '
                       'VALUES(?,?,?,?,?,?)', (position, 'owner', 'package', str(position), 'identity', dumps(receipt)))


def test_migrate_preserves_rowids_source_and_is_repeatable(tmp_path):
    source, target = tmp_path/'source.sqlite3', tmp_path/'target.sqlite3'
    source_database(source)
    original = source.read_bytes()
    assert migration.migrate(source, target, batch_size=1) == 3
    assert migration.migrate(source, target, batch_size=1) == 3
    assert source.read_bytes() == original
    with sqlite3.connect(target) as db:
        assert [row[0] for row in db.execute('SELECT rowid FROM instance_decisions ORDER BY rowid')] == [1, 3, 9]
        assert db.execute('SELECT count(*) FROM instance_state_blocks').fetchone()[0] == 1
        for text, in db.execute('SELECT result FROM instance_decisions'):
            assert decode_receipt(db, text)['decision']['state']['bars'] == 'repeated ' * 2000


def test_interruption_rolls_back_batch_and_resumes(tmp_path, monkeypatch):
    source, target = tmp_path/'source.sqlite3', tmp_path/'target.sqlite3'
    source_database(source)
    encode = migration.encode_receipt
    calls = 0

    def interrupt(db, receipt):
        nonlocal calls
        calls += 1
        result = encode(db, receipt)
        if calls == 2:
            raise KeyboardInterrupt
        return result

    monkeypatch.setattr(migration, 'encode_receipt', interrupt)
    with pytest.raises(KeyboardInterrupt):
        migration.migrate(source, target, batch_size=1)
    assert not target.exists()
    with closing(sqlite3.connect(target.with_name(target.name+'.migrating'))) as db:
        assert db.execute('SELECT cursor FROM receipt_storage_migration').fetchone()[0] == 1
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    monkeypatch.setattr(migration, 'encode_receipt', encode)
    assert migration.migrate(source, target, batch_size=1) == 3


def test_legacy_copy_preserves_post_release_decisions_and_old_reader(tmp_path):
    import json
    from factorlab.trading.storage import decode
    from factorlab.strategies.deployment_receipts import encode_receipt

    source, current, legacy = (tmp_path / name for name in ('source.db', 'current.db', 'legacy.db'))
    source_database(source)
    migration.migrate(source, current)
    with sqlite3.connect(current) as db:
        receipt = dict(event_id='new', decision=dict(state=dict(bars='new history ' * 2000)))
        db.execute('BEGIN')
        db.execute('INSERT INTO instance_decisions VALUES(?,?,?,?,?)',
                   ('owner', 'package', 'new', 'new-identity', encode_receipt(db, receipt)))
    assert migration.migrate(current, legacy, batch_size=1, legacy=True) == 4
    with sqlite3.connect(current) as before, sqlite3.connect(legacy) as after:
        assert migration.verify_receipts(before, after) == 4
        restored = [decode(json.loads(text)) for text, in after.execute(
            'SELECT result FROM instance_decisions ORDER BY rowid')]
        assert restored[-1] == receipt
        assert all('decision' in value for value in restored)
        assert [row[0] for row in after.execute('SELECT rowid FROM instance_decisions ORDER BY rowid')] == [1, 3, 9, 10]


def test_legacy_copy_rejects_existing_new_format_destination(tmp_path):
    source, current, wrong = (tmp_path / name for name in ('source.db', 'current.db', 'wrong.db'))
    source_database(source)
    migration.migrate(source, current)
    migration.migrate(source, wrong)
    with pytest.raises(ValueError, match='non-legacy receipt encoding'):
        migration.migrate(current, wrong, legacy=True)


def test_legacy_copy_resumes_interrupted_batch(tmp_path, monkeypatch):
    source, current, target = (tmp_path / name for name in ('source.db', 'current.db', 'legacy.db'))
    source_database(source)
    migration.migrate(source, current)
    original = migration.dumps
    calls = 0

    def interrupt(receipt):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt
        return original(receipt)

    monkeypatch.setattr(migration, 'dumps', interrupt)
    with pytest.raises(KeyboardInterrupt):
        migration.migrate(current, target, batch_size=1, legacy=True)
    assert not target.exists()
    monkeypatch.setattr(migration, 'dumps', original)
    assert migration.migrate(current, target, batch_size=1, legacy=True) == 3
    assert migration.migrate(current, target, legacy=True) == 3
    with sqlite3.connect(current) as before, sqlite3.connect(target) as after:
        assert migration.verify_receipts(before, after, legacy=True) == 3


def test_original_event_replays_into_snapshot_without_block_table(tmp_path):
    import json
    from factorlab.strategies.deployment import reduce_deployment_decision
    from factorlab.strategies.identity import content_identity
    from factorlab.trading.storage import encode

    receipt = dict(binding=dict(instance_id='owner'), package_id='package', event_id='next',
                   input_identity='identity', decision=dict(state=dict(bars='history ' * 2000)))
    with closing(sqlite3.connect(tmp_path/'legacy.sqlite3')) as db:
        db.executescript('CREATE TABLE strategy_registry(instance_id,binding);'
                         'CREATE TABLE instance_deployment(instance_id,active,checkpoint,watermark);'
                         'CREATE TABLE instance_decisions(instance_id,version,watermark,input_identity,result);'
                         'CREATE TABLE instance_dispatches(instance_id,version,watermark);')
        with db:
            db.execute('INSERT INTO strategy_registry VALUES(?,?)', ('owner', json.dumps(receipt['binding'])))
            db.execute('INSERT INTO instance_deployment VALUES(?,?,?,?)', ('owner', 'package', '{}', 'prior'))
        event = dict(kind='STRATEGY_DECISION_COMMITTED', receipt=encode(receipt),
                     previous_checkpoint=content_identity({}), previous_watermark='prior')
        with db:
            db.execute('BEGIN IMMEDIATE')
            reduce_deployment_decision(db, event)
        saved = db.execute('SELECT result FROM instance_decisions').fetchone()[0]
        assert decode_receipt(db, saved) == receipt
        assert db.execute('SELECT count(*) FROM instance_state_blocks').fetchone()[0] == 1
        with db:
            reduce_deployment_decision(db, dict(kind='STRATEGY_DECISION_ACKNOWLEDGED', receipt=encode(receipt)))
        assert db.execute('SELECT * FROM instance_dispatches').fetchall() == [('owner', 'package', 'next')]


def test_resume_source_copy_before_progress_marker(tmp_path):
    source, target = tmp_path/'source.sqlite3', tmp_path/'target.sqlite3'
    source_database(source)
    working = target.with_name(target.name + '.migrating')
    with closing(sqlite3.connect(source)) as original, closing(sqlite3.connect(working)) as db:
        original.backup(db)
    assert migration.migrate(source, target, batch_size=1) == 3


def test_process_exit_recovers_uncommitted_batch(tmp_path):
    source, target = tmp_path/'source.sqlite3', tmp_path/'target.sqlite3'
    source_database(source)
    script = '''
import os,sys
sys.path.insert(0,sys.argv[1])
from factorlab.strategies import deployment_storage_migration as m
original=m.encode_receipt
calls=0
def crash(db,receipt):
    global calls
    calls+=1
    value=original(db,receipt)
    if calls==2:
        os._exit(7)
    return value
m.encode_receipt=crash
m.migrate(sys.argv[2],sys.argv[3],batch_size=1)
'''
    source_root = Path(migration.__file__).resolve().parents[2]
    result = subprocess.run([sys.executable, '-I', '-c', script, str(source_root),
                             str(source), str(target)], timeout=30)
    assert result.returncode == 7
    assert not target.exists()
    assert migration.migrate(source, target, batch_size=1) == 3
