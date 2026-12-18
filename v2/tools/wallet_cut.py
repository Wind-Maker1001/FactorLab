"""Offline comparison of a sealed USD-M Portfolio and independently captured facts.

The capture file contains image (account_snapshot), proof (query_funding), and
optional balances (same scope, account_cut, through and USDT assets). Challenges
come from the two retained requests. The caller establishes capture provenance.
Available balance differences are observations across different reservation bases.
"""

import argparse
from collections import defaultdict
from contextlib import closing
from decimal import Decimal as D
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

from fl2.amounts import ledger_context
from fl2.execution import _load_journal
from fl2.host import _apply, _status
from fl2.ledger import Pool
from fl2.portfolio import Portfolio
from funding_attribution import attribute
from order_trace import replay
from synthetic_income import _index
from synthetic_orders import SyntheticOrders, _accepted_lots, _equal_scalar_fills
from unknown_audit import _scope


class _Receipts:
    _checked_report = staticmethod(Portfolio._checked_report)

    def __init__(self, db):
        self.db = db


def _amount(value):
    if not isinstance(value, str) or not D(value).is_finite():
        raise ValueError('missing exact amount')
    return D(value)


def _same_cut(row, scope, cut, through):
    return (
        isinstance(row, dict)
        and _scope(row) == _scope(scope)
        and row.get('account_cut') == cut
        and type(row.get('through')) is int
        and row['through'] == through
    )


def _events(db, image, pool):
    accepts, fills, minimum = {}, {}, {}
    ranks = defaultdict(int)
    booked, notices = {}, []
    for (raw,) in db.execute(
        "SELECT body FROM events WHERE json_extract(body,'$.kind') "
        "IN ('accept','fill','funding','funding_notice') ORDER BY seq"
    ):
        e = json.loads(raw)
        if e['kind'].startswith('funding'):
            row = e['income']
            key = row['symbol'], row['id']
            if e['kind'] == 'funding':
                if key in booked:
                    raise ValueError('repeated funding posting')
                booked[key] = e
            notices.append((key, e))
            continue
        oid = e['oid']
        identity = dict(symbol=e['symbol'], remote=e['remote'])
        if e['kind'] == 'accept':
            if accepts.setdefault(oid, identity) != identity:
                raise ValueError('conflicting acceptance')
            if 'submission' in e:
                minimum[oid] = max(minimum.get(oid, 0), _accepted_lots(e['submission']))
        else:
            if accepts.get(oid) != identity or e['fid'] in fills:
                raise ValueError('unpaired or duplicate fill')
            ranks[oid] += 1
            fill = {
                k: e[k]
                for k in ('oid', 'remote', 'symbol', 'qty', 'price', 'fee', 'executed_at', 'settle_at')
            }
            fill['allocation_seq'] = ranks[oid]
            fills[e['fid']] = fill
    for f in fills.values():
        oid = f['oid']
        minimum[oid] = minimum.get(oid, 0) - abs(f['qty'])
    if any(n > 0 for n in minimum.values()):
        raise ValueError('missing accepted execution')
    fields = ('symbol', 'remote', 'qty', 'filled', 'limit', 'tif', 'reduce_only')
    orders = {k: {f: o[f] for f in fields} for k, o in pool.pending.items() if o['status'] == 'LIVE'}
    positions = {s: pool.position(s) for s in pool.positions if pool.position(s)}
    for key, expected in [('positions', positions), ('open_orders', orders), ('acceptances', accepts)]:
        if json.dumps(image[key], sort_keys=True) != json.dumps(expected, sort_keys=True):
            raise ValueError('unmatched ' + key)
    if not _equal_scalar_fills(image['executions'], fills):
        raise ValueError('unmatched executions')
    return fills, booked, notices


def _funding(db, opening, pool, seq, scope, image, proof, requested):
    fills, booked, notices = _events(db, image, pool)
    income = _index(proof['payments'], scope)
    if income != _index(image['funding_income'], scope):
        raise ValueError('income coverage mismatch')
    ranks = proof.get('fill_ranks', {})
    if any(fid not in fills or type(rank) is not int for fid, rank in ranks.items()):
        raise ValueError('invalid funding ranks')
    for key, e in notices:
        if (
            income.get(key) != e['income']
            or not e.get('fill_ranks', {}).items() <= ranks.items()
            or not e.get('partial_ranks', {}).items() <= ranks.items()
        ):
            raise ValueError('inconsistent historical funding evidence')
    ids = {f['oid'] for f in fills.values()} | set(pool.pending)
    orders = replay(db, opening, pool, seq, 'perp', ids | requested)
    by_symbol = defaultdict(list)
    for oid in ids:
        for detail in orders[oid]['fills']:
            fid = detail['fid']
            f = fills[fid]
            for owner, qty in detail['allocation'].items():
                if qty:
                    by_symbol[f['symbol']].append(
                        dict(
                            account=scope['account'],
                            symbol=f['symbol'],
                            owner=owner,
                            id=json.dumps([fid, owner]),
                            qty=qty if f['qty'] > 0 else -qty,
                            time=f['executed_at'] * 1000,
                            exchange_rank=ranks.get(fid),
                        )
                    )
    groups = defaultdict(list)
    pinned = defaultdict(list)
    for key, event in notices:
        if 'fill_ranks' in event:
            pinned[key].append(event)
    simultaneous = defaultdict(dict)
    for fid, fill in fills.items():
        simultaneous[fill['symbol'], fill['executed_at'] * 1000][fid] = ranks.get(fid)
    payment_times = defaultdict(list)
    for payment in income.values():
        payment_times[payment["symbol"], payment["time"]].append(payment)
        groups[payment['symbol']].append(payment)
    for (symbol, stamp), tied in simultaneous.items():
        payments = payment_times.get((symbol, stamp))
        if not payments:
            continue
        values = list(tied.values()) + [p.get('exchange_rank') for p in payments]
        if None in values or len(set(values)) != len(values):
            raise ValueError('ambiguous simultaneous settlement')
        last = {}
        for fid, rank in tied.items():
            oid = fills[fid]['oid']
            if oid in last and rank <= last[oid]:
                raise ValueError('inconsistent execution order')
            last[oid] = rank
    details = []
    unposted = D(0)
    for symbol, payments in groups.items():
        result = attribute(scope['account'], symbol, {}, by_symbol[symbol], payments, verify_position=True)
        if not result['all_attributed']:
            raise ValueError('unresolved funding attribution')
        for row in payments:
            key = symbol, row['id']
            allocation = result['allocations'][row['id']]
            positions = result['positions'][row['id']]
            status = 'posted'
            if key not in booked:
                status = 'unposted'
                unposted += D(row['amount'])
            elif (
                _amount(booked[key]['amount']) != -D(row['amount'])
                or booked[key]['symbol'] != symbol
                or booked[key]['positions'] != positions
                or booked[key]['allocations'] != allocation
            ):
                status = 'difference'
            tied = simultaneous[symbol, row['time']]
            if any(
                e['positions'] != positions
                or e['allocations'] != allocation
                or not e['fill_ranks'].items() <= tied.items()
                for e in pinned[key]
            ):
                status = 'difference'
            details.append(
                dict(
                    posted=key in booked,
                    symbol=symbol,
                    id=row['id'],
                    time=row['time'],
                    amount=row['amount'],
                    status=status,
                    settlement_positions=positions,
                    expected_allocations=allocation,
                    recorded_allocations=booked.get(key, {}).get('allocations'),
                )
            )
    return details, unposted, orders


def _observations(out, balances, scope, cut, through, wallet, nav, available):
    if (
        not _same_cut(balances, scope, cut, through)
        or balances.get('source_complete') is not True
        or balances.get('account_id') != scope['account']
    ):
        return
    rows = [r for r in balances.get('assets', []) if r.get('asset') == 'USDT']
    if len(rows) != 1 or _amount(rows[0].get('walletBalance')) != wallet:
        return
    row = rows[0]
    if row.get('availableBalance') is not None:
        value = _amount(row['availableBalance'])
        out['exchange_available'] = dict(
            status='observed', value=str(value), exchange_minus_local=str(value - available)
        )
    if row.get('unrealizedProfit') is not None:
        pnl = _amount(row['unrealizedProfit'])
        delta = pnl - (nav - D(out['local']['wallet']))
        out['unrealized'] = dict(
            status='difference' if delta else 'matched', value=str(pnl), exchange_minus_local=str(delta)
        )
    if row.get('marginBalance') is not None:
        equity = _amount(row['marginBalance'])
        out['equity'] = dict(
            status='matched' if equity == nav else 'difference',
            margin_balance=str(equity),
            exchange_minus_local=str(equity - nav),
        )


def _pending_cut(db, opening, pool, seq, scope, image, proof, requested):
    traced = replay(db, opening, pool, seq, 'perp', set(pool.pending) | requested)
    orders = {oid: traced[oid].copy() for oid in pool.pending}
    for row in orders.values():
        row['terminal_reports'] = [r for r in row.pop('disposition_reports') if r['kind'] == 'terminal']
        row['missing_execution_lots'] = row.pop('awaiting_execution_lots', None)
    income = _index(proof['payments'], scope)
    if income != _index(image['funding_income'], scope):
        raise ValueError('income coverage mismatch')
    notices = []
    postings = {}
    for n, body in db.execute(
        "SELECT seq,body FROM events WHERE json_extract(body,'$.kind') "
        "IN ('funding_notice','funding') ORDER BY seq"
    ):
        event = json.loads(body)
        payment = event['income']
        key = payment['symbol'], payment['id']
        if income.get(key) != payment:
            raise ValueError('inconsistent historical funding evidence')
        if event['kind'] == 'funding_notice':
            notices.append(dict(journal_seq=n, delivery=event.get('delivery'), income=payment))
        else:
            if key in postings:
                raise ValueError('repeated funding posting')
            postings[key] = n
    for notice in notices:
        payment = notice['income']
        notice['posting_seq'] = postings.get((payment['symbol'], payment['id']))
    return dict(status='insufficient', scope=scope, orders=orders, funding_notices=notices), traced


def _outstanding(db, market, pool):
    # SyntheticOrders.receive creates its delivery schema lazily, before reading the feed.
    schema = {
        name
        for name, in market.execute(
            "SELECT name FROM sqlite_master WHERE name IN "
            "('outstanding_fills','feed_cut','accepted','terminal_oid','non_acceptance',"
            "'disputed','rejection_cut','collisions','outstanding')"
        )
    }
    if 'outstanding_fills' in schema:
        return bool(market.execute('SELECT 1 FROM outstanding_fills LIMIT 1').fetchone())
    if (
        schema
        or pool.remote_cursor
        or pool.pending
        or db.execute(
            "SELECT 1 FROM events WHERE seq>1 AND json_extract(body,'$.kind') "
            "NOT IN ('binding','account_control') LIMIT 1"
        ).fetchone()
    ):
        raise ValueError('missing outstanding fill history')
    return False


def _owner_reserves(pending, orders):
    for oid, item in pending.items():
        item['reserved_by_owner'] = orders[oid].get('reserved_by_owner')


def _audit(db, market, capture, challenge, funding_challenge, out, requested):
    opening = json.loads(db.execute('SELECT body FROM events ORDER BY seq LIMIT 1').fetchone()[0])
    scope = opening['adapter_scope']
    if (
        opening['kind'] != 'opening'
        or opening['asset'] != 'perp'
        or not _scope(scope)
        or scope['venue'] != 'usdm'
    ):
        raise ValueError('expected external USD-M Portfolio')
    pool = Pool('perp', opening['cash'])
    _load_journal(db, pool, lambda e: _apply(pool, e))
    seq = db.execute('SELECT max(seq) FROM events').fetchone()[0]
    if (
        not pool.simulation_id
        or opening['simulation_id'] != pool.simulation_id
        or market.execute('SELECT asset,id FROM simulation').fetchall() != [('perp', pool.simulation_id)]
    ):
        raise ValueError('unpaired simulation')
    Portfolio._check_prefix(_Receipts(db), market, pool.remote_cursor)
    count, first, tail = market.execute(
        'SELECT count(*),min(seq),coalesce(max(seq),0) FROM reports'
    ).fetchone()
    if count != tail or (count and first != 1) or tail < pool.remote_cursor:
        raise ValueError('incomplete report history')
    nav, margin, _ = pool.market.balances(pool)
    available = pool.available
    by_status = dict.fromkeys(('READY', 'UNKNOWN', 'LIVE', 'AWAITING_FILLS'), D(0))
    pending = {}
    for oid, order in pool.pending.items():
        status = order['status']
        held = pool.reservation(order)
        by_status[status] += held
        pending[oid] = dict(status=status, reserved=str(held))
    out.update(
        simulation_id=pool.simulation_id,
        seq=seq,
        cursor=pool.remote_cursor,
        local=dict(
            wallet=str(pool.cash),
            equity=str(nav),
            unrealized=str(nav - pool.cash),
            margin=str(margin),
            funding_charge=str(pool.funding),
            reserved=str(pool.reserved),
            available=str(available),
            coverage=dict(
                status='shortfall' if available < 0 else 'covered',
                shortfall=str(-available if available < 0 else D(0)),
                reserved_by_status={key: str(value) for key, value in by_status.items()},
            ),
        ),
    )
    out.update(control=pool.control, control_time=pool.control_time)
    if hasattr(pool, 'binding_time'):
        instances = _status(pool, seq, 'perp')['instances']
        for owner, instance in instances.items():
            binding = pool.state[owner]
            if instance['paused'] and 'pause_schedule' in binding:
                instance['pause_schedule'] = binding['pause_schedule']
        out['instances'] = instances
    if tail > pool.remote_cursor:
        out['local'].update(scope=scope, pending=pending)
        out['reports'] = dict(status='behind', cursor=pool.remote_cursor, tail=tail)
        # The market suffix is not a source of local execution or release evidence.
        if any(_scope(capture[k]) != _scope(scope) for k in ('image', 'proof') if k in capture):
            raise ValueError('unbound account evidence')
        ids = set(pool.pending) | requested
        if ids:
            orders = replay(db, opening, pool, seq, 'perp', ids)
            for row in orders.values():
                if row['status'] != 'insufficient':
                    row['missing_execution_lots'] = row.pop('awaiting_execution_lots', None)
            _owner_reserves(pending, orders)
            out['local']['orders'] = orders
        raise ValueError('undelivered reports')
    through = SyntheticOrders._through(market)
    out['through'] = through
    image, proof = capture['image'], capture['proof']
    cut = image['account_cut']
    if not isinstance(cut, str) or not cut.strip():
        raise ValueError('missing account cut')
    for row, token in [(image, challenge), (proof, funding_challenge)]:
        if (
            not _same_cut(row, scope, cut, through)
            or not isinstance(token, str)
            or not token.strip()
            or row.get('challenge') != token
            or row.get('complete') is not True
            or row.get('account_lifetime') is not True
        ):
            raise ValueError('incomplete or unbound evidence')
    if image['cash_basis'] != 'usdm_wallet' or proof['authoritative'] is not True:
        raise ValueError('invalid wallet basis or funding source')
    wallet = _amount(image['cash'])
    out['account_cut'] = cut
    out['local']['pending'] = pending
    outstanding = _outstanding(db, market, pool)
    if (
        any(
            o['status'] not in ('READY', 'LIVE')
            or 'cancel_id' in o
            or 'cancel_requested' in o
            or o.get('observed_lots', 0) > o['filled']
            for o in pool.pending.values()
        )
        or outstanding
    ):
        out['pending_cut'], orders = _pending_cut(db, opening, pool, seq, scope, image, proof, requested)
        _owner_reserves(pending, orders)
        if requested:
            out['requested_orders'] = {oid: orders[oid] for oid in sorted(requested)}
        raise ValueError('unresolved orders')
    details, net, orders = _funding(db, opening, pool, seq, scope, image, proof, requested)
    _owner_reserves(pending, orders)
    if requested:
        out['requested_orders'] = {oid: orders[oid] for oid in sorted(requested)}
    delta = wallet - pool.cash - net
    state = (
        'difference'
        if any(d['status'] == 'difference' for d in details)
        else 'unposted' if any(d['status'] == 'unposted' for d in details) else 'matched'
    )
    out['funding'] = dict(status=state, payments=details, unposted_net=str(net))
    out['wallet'] = dict(
        status='difference' if delta else 'unposted' if any(not d['posted'] for d in details) else 'matched',
        value=str(wallet),
        wallet_minus_local=str(wallet - pool.cash),
        after_unposted=str(delta),
    )
    _observations(out, capture.get('balances'), scope, cut, through, wallet, nav, pool.available)


@ledger_context()
def compare(directory, capture, *, challenge, funding_challenge, order_ids=()):
    requested = set(order_ids)
    out = {
        k: dict(status='insufficient')
        for k in ('wallet', 'funding', 'equity', 'unrealized', 'exchange_available')
    }
    out['trading_authorized'] = False
    try:
        with tempfile.TemporaryDirectory() as scratch:

            def reader(name):
                for suffix in ('', '-wal', '-journal'):
                    path = Path(directory) / (name + suffix)
                    if not suffix or path.exists():
                        shutil.copyfile(path, Path(scratch) / path.name)
                return closing(sqlite3.connect((Path(scratch) / name).as_uri() + '?mode=ro', uri=True))

            with reader('perp-pool.sqlite') as db, reader('perp-market.sqlite') as market:
                db.execute('BEGIN')
                market.execute('BEGIN')
                _audit(db, market, capture, challenge, funding_challenge, out, requested)
    except (
        OSError,
        sqlite3.Error,
        ValueError,
        KeyError,
        TypeError,
        ArithmeticError,
        IndexError,
        AttributeError,
    ) as exc:
        out['reason'] = str(exc)
    return out


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sealed_directory', type=Path)
    parser.add_argument('capture', type=Path)
    parser.add_argument('challenge')
    parser.add_argument('funding_challenge')
    parser.add_argument(
        '--order', action='append', default=[], help='Trace a local order at this cut (repeatable)'
    )
    args = parser.parse_args()
    print(
        json.dumps(
            compare(
                args.sealed_directory,
                json.loads(args.capture.read_text(encoding='utf-8')),
                challenge=args.challenge,
                funding_challenge=args.funding_challenge,
                order_ids=args.order,
            ),
            sort_keys=True,
        )
    )
