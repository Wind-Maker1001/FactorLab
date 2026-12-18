"""python tools/order_trace.py SEALED_HOST_DIRECTORY ASSET OID [OID ...]
Only for quiescent offline Host journals. Counts are unsigned lots by owner.
recorded_fee totals posted executions only; null means no execution evidence.
acceptances lists journal reports, not distinct orders or reconciliation confirmations.
closed_by identifies the event that removed pending responsibility, not a venue reason.
execution describes posted lots only. Disposition reports retain their own journal order.
seq is local journal order. Missing remote identifiers and times remain null.
"""

from decimal import Decimal
import json
from pathlib import Path
import shutil
import sqlite3
import argparse
import tempfile


def replay(db, opening, loaded, seq, asset, ids):
    from fl2.host import _apply
    from fl2.ledger import Pool

    if db.execute('SELECT 1 FROM checkpoint WHERE seq > ?', (seq,)).fetchone():
        raise ValueError('checkpoint beyond event history')
    pool = Pool(asset, opening['cash'])
    rows = {}
    seen = set()
    last = 0
    for n, body in db.execute('SELECT seq,body FROM events ORDER BY seq'):
        if n != last + 1:
            raise ValueError('journal gap')
        last = n
        e = json.loads(body)
        kind, oid = e['kind'], e.get('oid')
        if kind == 'decision':
            for key, order in e['orders'].items():
                if key not in ids:
                    continue
                original = order['owners']
                if (
                    key in rows
                    or order['filled'] != 0
                    or not original
                    or any(type(q) is not int or q < 0 for q in original.values())
                    or sum(original.values()) != abs(order['qty'])
                    or not order['qty']
                ):
                    raise ValueError('invalid original allocation')
                rows[key] = dict(
                    decision_seq=n,
                    reserve_per_lot=order.get('reserve'),
                    symbol=order['symbol'],
                    side='BUY' if order['qty'] > 0 else 'SELL',
                    original=original,
                    filled=dict.fromkeys(original, 0),
                    fills=[],
                    acceptances=[],
                    disposition_reports=[],
                )
        row = rows.get(oid)
        if oid in ids and not row and kind in ('fill', 'terminal', 'not_accepted', 'sending', 'accept'):
            raise ValueError('missing decision')
        if row and kind == 'fill':
            if not e.get('fid') or e['fid'] in seen:
                raise ValueError('missing or repeated execution identity')
            seen.add(e['fid'])
            before = pool.positions.get(row['symbol'], {}).copy()
        if (
            row
            and kind == 'terminal'
            and oid not in pool.pending
            and e['cumulative'] != sum(row['filled'].values())
        ):
            raise ValueError('conflicting closed quantity')
        _apply(pool, e)
        if not row:
            continue
        if kind == 'fill':
            after = pool.positions[row['symbol']]
            allocation = {k: abs(after.get(k, 0) - before.get(k, 0)) for k in row['original']}
            if sum(allocation.values()) != abs(e['qty']):
                raise ValueError('unattributed execution')
            for k, q in allocation.items():
                row['filled'][k] += q
            row['fills'].append(dict(seq=n, fid=e['fid'], allocation=allocation,
                                     executed_at=e.get('executed_at'), fee=str(e['fee'])))
        elif kind == 'accept':
            row['acceptances'].append(dict(seq=n, remote=e.get('remote'), accepted_at=e.get('accepted_at')))
        if kind in ('terminal', 'not_accepted', 'cancel_attempt', 'cancel_rejected', 'cancel_not_accepted'):
            fields = ('reason', 'cumulative', 'ended_at', 'cancel_id', 'rejected_at', 'observed_ns')
            row['disposition_reports'].append(dict(seq=n, kind=kind, **{k: e[k] for k in fields if k in e}))
        if kind in ('fill', 'terminal', 'not_accepted') and oid not in pool.pending and 'closed_seq' not in row:
            row.update(closed_seq=n, closed_by=kind)
    if (last != seq or pool.pending != loaded.pending or pool.positions != loaded.positions
            or pool.fees != loaded.fees):
        raise ValueError('event and loaded cuts disagree')
    for oid, row in rows.items():
        pending = pool.pending.get(oid)
        if pending is None and 'closed_seq' not in row:
            raise ValueError('missing closure')
        remaining = pending['owners'] if pending else dict.fromkeys(row['original'], 0)
        released = {k: q - row['filled'][k] - remaining[k] for k, q in row['original'].items()}
        if any(q < 0 or (pending and q) for q in released.values()):
            raise ValueError('allocation mismatch')
        fees = [Decimal(fill['fee']) for fill in row['fills']]
        posted = sum(row['filled'].values())
        row.update(
            execution='FULL' if posted == sum(row['original'].values()) else 'PARTIAL' if posted else 'NONE',
            recorded_fee=str(sum(fees)) if fees else None,
            status=pending['status'] if pending else 'CLOSED',
            outstanding=remaining,
            released=released,
            order_reserved=str(pool.reservation(pending)) if pending else '0',
        )
        unit = row['reserve_per_lot']
        row['reserved_by_owner'] = (
            {owner: str(Decimal(unit) * remaining[owner]) for owner in row['original']}
            if unit is not None else None
        )
        if pending and 'terminal' in pending:
            row['awaiting_execution_lots'] = pending['terminal'] - pending['filled']
    return {oid: rows.get(oid, dict(status='insufficient', reason='missing decision')) for oid in ids}


def trace(directory, asset, ids):
    from fl2.host import _journal_cut

    if asset not in ('perp', 'stock') or not ids:
        raise ValueError('expected asset and order IDs')
    source = Path(directory) / (asset + '-pool.sqlite')
    cut = dict(asset=asset)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for suffix in ('', '-wal', '-journal'):
                path = source.with_name(source.name + suffix)
                if not suffix or path.exists():
                    shutil.copyfile(path, Path(tmp) / path.name)
            with _journal_cut(tmp, asset) as (db, opening, loaded, seq):
                cut.update(simulation_id=loaded.simulation_id, seq=seq)
                orders = replay(db, opening, loaded, seq, asset, set(ids))
                return dict(
                    cut,
                    status=(
                        'insufficient'
                        if any(r['status'] == 'insufficient' for r in orders.values())
                        else 'ok'
                    ),
                    orders=orders,
                )
    except (ValueError, KeyError, TypeError, ArithmeticError, sqlite3.Error, OSError) as exc:
        return dict(cut, status='insufficient', reason=str(exc))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sealed_directory', type=Path)
    parser.add_argument('asset', choices=('stock', 'perp'))
    parser.add_argument('oids', nargs='+')
    args = parser.parse_args()
    print(json.dumps(trace(args.sealed_directory, args.asset, args.oids), sort_keys=True))


if __name__ == '__main__':
    main()
