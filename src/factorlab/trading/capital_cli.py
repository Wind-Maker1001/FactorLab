"""Operator commands submitted to the running account owner through its journal."""
from argparse import ArgumentParser
from contextlib import closing
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from datetime import datetime, timezone
import json
from pathlib import Path

from factorlab.errors import DataQualityError

from .portfolio_execution import PortfolioStore
from .storage import decode, dumps


def enqueue(store, account_id, command_id, request, *, event_writer=None):
    if event_writer is not None:
        event_writer.resume()
    with store.transaction():
        if not store.capital_policy.is_configured(account_id):
            raise ValueError('configured account required in this portfolio database')
        row = store.db.execute(
            'SELECT request FROM capital_commands WHERE account=? AND command=?',
            (account_id, command_id)).fetchone()
        if row is not None:
            if decode(json.loads(row[0])) != request:
                raise ValueError('capital command identity conflicts with original request')
            return
        if event_writer is None:
            _require_unreplicated_commands(store.db)
            store.db.execute('INSERT INTO capital_commands VALUES (?,?,?,NULL)',
                             (account_id, command_id, dumps(request)))
            return
        original = dict(event_id=dumps(['capital-command', account_id, command_id]), targets=['portfolio'],
                        kind='CAPITAL_COMMAND_ENQUEUED', account_id=account_id, command_id=command_id,
                        request=json.loads(dumps(request)))
    event_writer.submit(original, committed_at=datetime.now(timezone.utc).isoformat())


def command_result(store, account_id, command_id):
    row = store.db.execute('SELECT result FROM capital_commands WHERE account=? AND command=?',
                           (account_id, command_id)).fetchone()
    if row is None:
        raise KeyError(command_id)
    return dict(status='PENDING') if row[0] is None else decode(json.loads(row[0]))


def _require_unreplicated_commands(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dr_replay_identity'").fetchone():
        raise PermissionError('replicated capital commands require their account event writer')


def process_command(manager, account_id, *, operating_errors=()):
    """Process one queued operation on the existing account owner's turn."""
    db = manager.store.db
    row = db.execute('SELECT command,request FROM capital_commands WHERE account=? AND result IS NULL '
                     'ORDER BY rowid LIMIT 1', (account_id,)).fetchone()
    if row is None:
        return
    if manager.event_writer is None:
        _require_unreplicated_commands(db)
    command, payload = row
    request = decode(json.loads(payload))
    action = request.pop('action')
    try:
        if manager.event_writer is not None:
            manager.event_writer.resume()
            if command_result(manager.store, account_id, command)['status'] != 'PENDING':
                return
        if action not in {'snapshot', 'history', 'change', 'advance', 'release', 'performance', 'amend_budget'}:
            raise ValueError('unsupported capital command')
        if action in {'snapshot', 'history'}:
            data = getattr(manager, action)(account_id)
        else:
            data = getattr(manager, action)(account_id=account_id, **request)
    except (ValueError, KeyError, DataQualityError, PermissionError, TimeoutError, ConnectionError,
            *operating_errors) as error:
        if manager.event_writer is not None and manager.event_writer.admission.pending() is not None:
            # An offsite-admitted result may still take effect after a lost ACK.
            # Keep the original command queued for the owner's next turn.
            return
        result = dict(status='REJECTED', reason=str(error))
    else:
        if action == 'history':
            data = [dict(entry, result=asdict(entry['result'])) for entry in data]
        if action == 'performance':
            data['returns'] = asdict(data['returns'])
        result = dict(status='COMPLETE', data=asdict(data) if is_dataclass(data) else data)
    if manager.event_writer is not None:
        manager.event_writer.submit(dict(
            event_id=dumps(['capital-command-result', account_id, command]), targets=['portfolio'],
            kind='CAPITAL_COMMAND_COMPLETED', account_id=account_id, command_id=command,
            original_request=payload, result=json.loads(dumps(result))),
            committed_at=datetime.now(timezone.utc).isoformat())
    else:
        with manager.store.transaction():
            db.execute('UPDATE capital_commands SET result=? WHERE account=? AND command=?',
                       (dumps(result), account_id, command))


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path, help='existing portfolio SQLite database')
    parser.add_argument('account', help='bound simulation account identity')
    parser.add_argument('command', help='unique command identity')
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('result', 'snapshot', 'history'):
        commands.add_parser(action)
    amendment = commands.add_parser('amend_budget')
    amendment.add_argument('event_id')
    amendment.add_argument('expected_budget', type=Decimal)
    amendment.add_argument('budget', type=Decimal)
    change = commands.add_parser('change')
    change.add_argument('event_id')
    change.add_argument('amount', type=Decimal)
    change.add_argument('--source')
    change.add_argument('--destination')
    change.add_argument('--mode', choices=['EXACT', 'STAGED'], default='EXACT')
    advance = commands.add_parser('advance')
    advance.add_argument('event_id')
    advance.add_argument('step_id')
    advance.add_argument('--reduction-plan')
    release = commands.add_parser('release')
    release.add_argument('event_id')
    release.add_argument('strategy_id')
    performance = commands.add_parser('performance')
    performance.add_argument('strategy_id')
    values = vars(parser.parse_args(argv))
    database, account, command = (values.pop(key) for key in ('database', 'account', 'command'))
    if not database.is_file():
        parser.error('existing portfolio database required')
    with closing(PortfolioStore(database)) as store:
        if values['action'] != 'result':
            enqueue(store, account, command, values)
        print(json.dumps(command_result(store, account, command), ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
