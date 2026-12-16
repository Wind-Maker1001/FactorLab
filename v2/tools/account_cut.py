"""Compare a sealed external stock Portfolio pair with a saved synthetic account_snapshot.

The caller supplies the independently retained challenge and account_cut from the
capture, not a new challenge. This checks recorded facts, not transport provenance.
"""
import argparse
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import tempfile

from fl2.amounts import ledger_context
from fl2.ledger import Pool
from fl2.host import _apply
from recovery_evidence import _copy, _reports
from order_trace import replay
from synthetic_orders import SyntheticOrders, _accepted_lots, _equal_scalar_fills
from unknown_audit import _scope


def _compare(db, market, pool, scope, image, challenge, account_cut, out):
    through = SyntheticOrders._through(market)
    out['through'] = through
    if not scope or _scope(scope) is None or scope['venue'] != 'alpaca' or _scope(image) != _scope(scope):
        raise ValueError('missing or different account scope')
    if not all(isinstance(x, str) and x.strip() for x in (challenge, account_cut)) or (
            image.get('challenge') != challenge or image.get('account_cut') != account_cut):
        raise ValueError('unbound capture')
    if (image.get('complete') is not True or image.get('account_lifetime') is not True
            or type(image.get('through')) is not int or image['through'] != through
            or out['reports']['status'] != 'caught_up'):
        raise ValueError('incomplete or different delivery cut')
    if (image.get('cash_basis') != 'stock_cash' or not isinstance(image.get('cash'), str)
            or not Decimal(image['cash']).is_finite() or any(type(image.get(k)) is not dict
                for k in ('positions', 'open_orders', 'acceptances', 'executions'))):
        raise ValueError('missing account facts or wrong cash basis')
    if any(o['status'] not in ('READY', 'LIVE') or 'cancel_id' in o or 'cancel_requested' in o
           or o.get('observed_lots', 0) > o['filled'] for o in pool.pending.values()):
        raise ValueError('unresolved order evidence')
    if market.execute('SELECT 1 FROM outstanding_fills LIMIT 1').fetchone():
        raise ValueError('outstanding fills')
    accepts, fills, minimum, ranks = {}, {}, {}, {}
    for raw, in db.execute("SELECT body FROM events WHERE json_extract(body,'$.kind') IN ('accept','fill') ORDER BY seq"):
        e = json.loads(raw)
        oid = e['oid']
        identity = dict(symbol=e['symbol'], remote=e['remote'])
        if e['kind'] == 'accept':
            if accepts.setdefault(oid, identity) != identity:
                raise ValueError('conflicting acceptance')
            if 'submission' in e:
                minimum[oid] = max(minimum.get(oid, 0), _accepted_lots(e['submission']))
        else:
            ranks[oid] = ranks.get(oid, 0) + 1
            row = {k: e[k] for k in ('oid', 'remote', 'symbol', 'qty', 'price', 'fee', 'executed_at', 'settle_at')}
            row['allocation_seq'] = ranks[oid]
            fills[e['fid']] = row
    for row in fills.values():
        oid = row['oid']
        if accepts.get(oid) != dict(symbol=row['symbol'], remote=row['remote']):
            raise ValueError('unpaired execution')
        minimum[oid] = minimum.get(oid, 0) - abs(row['qty'])
    if any(q > 0 for q in minimum.values()):
        raise ValueError('missing accepted executions')
    fields = ('symbol', 'remote', 'qty', 'filled', 'limit', 'tif', 'reduce_only')
    orders = {oid: {k: o[k] for k in fields} for oid, o in pool.pending.items() if o['status'] == 'LIVE'}
    positions = {s: pool.position(s) for s in pool.positions if pool.position(s)}
    for key, required in [('acceptances', ('symbol', 'remote')), ('open_orders', fields),
                          ('executions', ('oid', 'remote', 'symbol', 'qty', 'price', 'fee',
                                          'executed_at', 'settle_at', 'allocation_seq'))]:
        for item in image[key].values():
            if not isinstance(item, dict) or any(k not in item or (k != 'settle_at' and item[k] is None)
                                                 for k in required):
                raise ValueError('incomplete ' + key)
    differences = []
    if Decimal(image['cash']) != pool.cash:
        differences.append('cash')
    for key, expected in [('positions', positions), ('open_orders', orders), ('acceptances', accepts)]:
        if json.dumps(image[key], sort_keys=True) != json.dumps(expected, sort_keys=True):
            differences.append(key)
    if not _equal_scalar_fills(image['executions'], fills):
        differences.append('executions')
    out.update(status='difference' if differences else 'matched_stock_facts', differences=differences)


@ledger_context()
def compare(directory, image, *, challenge, account_cut):
    out = dict(status='insufficient', trading_authorized=False)
    try:
        with tempfile.TemporaryDirectory() as scratch:
            tmp = Path(scratch)
            for name in ('stock-pool.sqlite', 'stock-market.sqlite'):
                _copy(Path(directory) / name, tmp)
            def read(name):
                return closing(sqlite3.connect((tmp / name).as_uri() + '?mode=ro', uri=True))
            with read('stock-pool.sqlite') as db, read('stock-market.sqlite') as market:
                db.execute('BEGIN')
                market.execute('BEGIN')
                opening = json.loads(db.execute('SELECT body FROM events ORDER BY seq LIMIT 1').fetchone()[0])
                if opening['kind'] != 'opening' or opening['asset'] != 'stock' or not opening.get('adapter_scope'):
                    raise ValueError('expected external stock journal')
                from fl2.execution import _load_journal
                pool = Pool('stock', opening['cash'])
                _load_journal(db, pool, lambda event: _apply(pool, event))
                seq = db.execute('SELECT max(seq) FROM events').fetchone()[0]
                if pool.simulation_id != opening['simulation_id']:
                    raise ValueError('checkpoint identity mismatch')
                orders = replay(db, opening, pool, seq, 'stock', set(pool.pending))
                out.update(simulation_id=pool.simulation_id, seq=seq, control=pool.control, pending=orders,
                           cash=str(pool.cash), unsettled=str(sum((Decimal(v) for _, v in pool.unsettled), Decimal(0))),
                           reserved=str(pool.reserved), available=str(pool.available))
                out['reports'] = _reports(db, market, 'stock', pool)
                _compare(db, market, pool, opening['adapter_scope'], image, challenge, account_cut, out)
    except (OSError, sqlite3.Error, ArithmeticError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        out['reason'] = str(exc)
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('challenge')
    parser.add_argument('account_cut')
    args = parser.parse_args()
    print(json.dumps(compare(args.directory, json.loads(args.snapshot.read_text(encoding='utf-8')),
                             challenge=args.challenge, account_cut=args.account_cut), sort_keys=True))
