"""Read a quiescent, sealed Host pair. Local report coverage is not account reconciliation."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

from fl2.host import _journal_cut
from fl2.portfolio import Portfolio
from order_trace import replay


class _Receipts:
    _checked_report = staticmethod(Portfolio._checked_report)

    def __init__(self, db):
        self.db = db


def _copy(source, tmp):
    for suffix in ('', '-wal', '-journal'):
        path = source.with_name(source.name + suffix)
        if not suffix or path.exists():
            shutil.copyfile(path, tmp / path.name)


def _reports(db, market, asset, account):
    pair = market.execute('SELECT asset,id FROM simulation').fetchall()
    if not account.simulation_id or pair != [(asset, account.simulation_id)]:
        raise ValueError('simulation pair mismatch')
    cursor = account.remote_cursor
    count, low, tail = market.execute('SELECT count(*), min(seq), coalesce(max(seq),0) FROM reports').fetchone()
    if count != tail or (count and low != 1) or tail < cursor:
        raise ValueError('incomplete Exchange report history')
    Portfolio._check_prefix(_Receipts(db), market, cursor)
    return dict(status='caught_up' if cursor == tail else 'behind', tail=tail, cursor=cursor)


def evidence(directory, asset, ids=()):
    if asset not in ('stock', 'perp'):
        raise ValueError('expected stock or perp')
    out = dict(asset=asset, independent_reconciliation='insufficient', trading_authorized=False)
    errors = (OSError, sqlite3.Error, ValueError, KeyError, TypeError, ArithmeticError)
    try:
        with tempfile.TemporaryDirectory() as scratch:
            tmp = Path(scratch)
            _copy(Path(directory) / f'{asset}-pool.sqlite', tmp)
            with _journal_cut(tmp, asset) as (db, opening, account, seq):
                if 'adapter_scope' in opening:
                    raise ValueError('expected local simulation')
                orders = replay(db, opening, account, seq, asset, set(ids) | set(account.pending))
                pending = account.pending
                out.update(simulation_id=account.simulation_id, seq=seq, control=account.control,
                           paused=sorted(k for k, v in account.state.items() if v.get('paused')),
                           reserved=str(account.reserved), orders=orders,
                           unknown=sorted(k for k, o in pending.items() if o['status'] == 'UNKNOWN'),
                           awaiting_fills={k: o['terminal'] - o['filled'] for k, o in pending.items()
                                           if o['status'] == 'AWAITING_FILLS'},
                           cancel_pending=sorted(k for k, o in pending.items()
                                                 if 'cancel_id' in o or 'cancel_requested' in o))
                source = Path(directory) / f'{asset}-market.sqlite'
                try:
                    _copy(source, tmp)
                    with closing(sqlite3.connect((tmp / source.name).as_uri() + '?mode=ro', uri=True)) as market:
                        market.execute('BEGIN')
                        out['reports'] = _reports(db, market, asset, account)
                except errors as exc:
                    out['reports'] = dict(status='insufficient', reason=str(exc))
    except errors as exc:
        return dict(out, status='insufficient', reason=str(exc))
    incomplete = out['reports']['status'] == 'insufficient' or any(
        row['status'] == 'insufficient' for row in out['orders'].values())
    out['status'] = 'insufficient' if incomplete else 'local_evidence'
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sealed_directory', type=Path)
    parser.add_argument('asset', choices=('stock', 'perp'))
    parser.add_argument('oids', nargs='*', help='additional historical orders; pending orders always included')
    args = parser.parse_args()
    print(json.dumps(evidence(args.sealed_directory, args.asset, args.oids), sort_keys=True))
