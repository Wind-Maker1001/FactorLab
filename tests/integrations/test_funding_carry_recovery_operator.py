from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace

import pytest

from factorlab.strategies.identity import content_identity
from factorlab.trading.storage import dumps
from tools import recover_p16_04_turnover as recovery


@pytest.mark.parametrize('mutation', ['none', 'unreconciled', 'unknown', 'receipt_error', 'owned', 'outbox', 'untracked'])
def test_owner_receipt_preserves_other_instance_open_orders(mutation):
    report = {'account': dict(reconciled=True, unknown=[], receipt_error=False,
        account_observed_at='2026-12-02T17:58:22+00:00',
        open_orders=[dict(client_order_id='original-grid-order')])}
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_order_owners(client_id,instance_id)')
        db.execute('CREATE TABLE demo_instance_outbox(payload,completed)')
        db.execute('INSERT INTO demo_order_owners VALUES(?,?)', ('original-grid-order', 'original-grid'))
        if mutation == 'unreconciled':
            report['account']['reconciled'] = False
        elif mutation == 'unknown':
            report['account']['unknown'] = ['unresolved']
        elif mutation == 'receipt_error':
            report['account']['receipt_error'] = True
        elif mutation == 'owned':
            db.execute('INSERT INTO demo_order_owners VALUES(?,?)', ('unexpected', recovery.OWNER))
        elif mutation == 'outbox':
            db.execute('INSERT INTO demo_instance_outbox VALUES(?,0)',
                (dumps({'receipt': {'binding': {'instance_id': recovery.OWNER}}}),))
        elif mutation == 'untracked':
            report['account']['open_orders'].append(dict(client_order_id='foreign'))
        if mutation in {'unreconciled', 'unknown', 'receipt_error', 'owned', 'outbox'}:
            with pytest.raises(ValueError):
                recovery.owner_recovery_facts(SimpleNamespace(db=db), report)
        else:
            facts = recovery.owner_recovery_facts(SimpleNamespace(db=db), report)
            assert facts['orders'] == []
            assert facts['positions'] == []
            assert facts['untracked_orders'] == (['foreign'] if mutation == 'untracked' else [])
            assert facts['owner_receipt_identity'] == content_identity(report)


@pytest.mark.parametrize('mutation', ['none', 'cursor', 'event_id', 'payload', 'checkpoint'])
def test_recovery_requires_original_cursor_frozen_input_and_checkpoint(monkeypatch, mutation):
    start = datetime(2026, 9, 29, tzinfo=timezone.utc)
    checkpoint = {'history_hours': 1320}
    event = {'event_id': 'frozen-original', 'historical': True, 'symbols': {}}
    monkeypatch.setattr(recovery, 'FROZEN_EVENT', event['event_id'])
    monkeypatch.setattr(recovery, 'FROZEN_INPUT', content_identity(event))
    monkeypatch.setattr(recovery, 'CHECKPOINT', content_identity(checkpoint))
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_history_warmup '
                   '(instance_id,package_id,start_at,end_at,cursor_at)')
        db.execute('CREATE TABLE demo_history_warmup_batches '
                   '(instance_id,package_id,event_id,payload)')
        cursor = start + timedelta(hours=1320 if mutation != 'cursor' else 0)
        db.execute('INSERT INTO demo_history_warmup VALUES(?,?,?,?,?)',
            (recovery.OWNER, 'original', start.isoformat(),
             (start + timedelta(hours=1440)).isoformat(), cursor.isoformat()))
        identity = event['event_id'] if mutation != 'event_id' else 'replacement-identity'
        if mutation == 'payload':
            event['historical'] = False
        db.execute('INSERT INTO demo_history_warmup_batches VALUES(?,?,?,?)',
                   (recovery.OWNER, 'original', identity, dumps(event)))
        if mutation == 'checkpoint':
            checkpoint['history_hours'] = 0
        if mutation == 'none':
            assert recovery.frozen_batch(SimpleNamespace(db=db), 'original', checkpoint) == event
        else:
            with pytest.raises(ValueError):
                recovery.frozen_batch(SimpleNamespace(db=db), 'original', checkpoint)
