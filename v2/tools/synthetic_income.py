"""Signed paper USD-M lifetime income at a challenged account cut."""

import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import uuid4

from fl2.usdm import Futures
from fl2.amounts import split
from funding_attribution import attribute


def _amount(value):
    if not isinstance(value, str) or not Decimal(value).is_finite():
        raise ValueError('exact signed income required')
    return Decimal(value)


def _index(rows, scope):
    if not isinstance(rows, list):
        raise ValueError('missing lifetime income')
    result = {}
    for row in rows:
        if (
            not isinstance(row, dict)
            or any(row.get(k) != v for k, v in scope.items())
            or row.get('asset') != 'USDT'
            or type(row.get('time')) is not int
            or type(row.get('position')) is not int
            or not row['position']
            or not all(isinstance(row.get(k), str) and row[k] for k in ('id', 'symbol'))
            or 'exchange_rank' in row
            and type(row['exchange_rank']) is not int
        ):
            raise ValueError('invalid income identity')
        amount, mark, rate = (_amount(row[k]) for k in ('amount', 'mark', 'rate'))
        expected = -row['position'] * Futures.unit * mark * rate
        if mark <= 0 or amount != expected.quantize(Decimal('1e-8'), rounding=ROUND_HALF_UP):
            raise ValueError('inconsistent settlement')
        key = row['symbol'], row['id']
        if result.setdefault(key, row) != row:
            raise ValueError('conflicting income')
    return result


def _extends(prior, order, positions, allocations):
    return (
        prior['fill_ranks'].items() <= order.items()
        and prior['positions'] == positions
        and prior['allocations'] == allocations
    )


def reconcile(adapter, venue, account, journal, image, fills, wallet, post, generation):
    query = getattr(adapter._transport, 'query_funding', None)
    if query is None:
        return False
    request = dict(
        adapter.scope, challenge=uuid4().hex, account_cut=image['account_cut'], through=image['through']
    )
    try:
        proof = query(dict(request))
        if (
            not isinstance(proof, dict)
            or any(proof.get(k) != v for k, v in request.items())
            or type(proof.get('through')) is not int
            or proof.get('complete') is not True
            or proof.get('authoritative') is not True
            or proof.get('account_lifetime') is not True
            or not venue.online
            or generation != adapter.generation
        ):
            return False
        income = _index(proof.get('payments'), adapter.scope)
        if income != _index(image.get('funding_income'), adapter.scope):
            return False
        ranks = proof.get('fill_ranks', {})
        if not isinstance(ranks, dict) or any(
            fid not in fills or type(rank) is not int for fid, rank in ranks.items()
        ):
            return False
        partial = {}
        booked = {}
        pinned = {}
        for (body,) in journal.execute(
            "SELECT body FROM events WHERE json_extract(body,'$.kind') IN ('funding_notice','funding') ORDER BY seq"
        ):
            event = json.loads(body)
            row = event['income']
            key = row['symbol'], row['id']
            if income.get(key) != row:
                return False
            if 'partial_ranks' in event:
                partial[key] = event['partial_ranks']
                if not partial[key].items() <= ranks.items():
                    return False
            if 'fill_ranks' in event:
                if not event['fill_ranks'].items() <= ranks.items():
                    return False
                pinned[key] = event
            if event['kind'] == 'funding':
                booked[key] = event
        # Wallet arithmetic is independent of ownership. Never reconstruct an
        # earlier cut from the balance available to a later audit reader.
        def observe(outstanding):
            net = sum((Decimal(income[key]['amount']) for key in outstanding), Decimal(0))
            delta = wallet - (account.cash + net)
            adapter._wallet = account, generation, dict(
                status='difference' if delta else 'unposted' if outstanding else 'matched',
                account_cut=image['account_cut'], through=image['through'], time=account.time,
                cursor=account.remote_cursor, local=str(account.cash), wallet=str(wallet),
                unposted_count=len(outstanding), unposted_net=str(net), delta=str(delta))

        if isinstance(image['account_cut'], str) and image['account_cut'].strip():
            observe(income.keys() - booked.keys())
        if not income:
            return wallet == account.cash
        by_symbol = defaultdict(list)
        simultaneous = defaultdict(dict)
        # Replay the same Hamilton split over the original, then remaining, claims.
        remaining = {}
        for (body,) in journal.execute(
            "SELECT body FROM events WHERE json_extract(body,'$.kind')='decision' "
            "AND instr(json_extract(body,'$.orders'), ':') > 0 ORDER BY seq"
        ):
            for oid, order in json.loads(body)['orders'].items():
                remaining[oid] = order['owners']
        for fid, f in fills.items():
            stamp = f['executed_at'] * 1000
            symbol = f['symbol']
            owners = remaining[f['oid']]
            for owner, qty in split(f['qty'], owners).items():
                owners[owner] -= abs(qty)
                by_symbol[symbol].append(
                    dict(
                        account=adapter.scope['account'],
                        symbol=symbol,
                        id=json.dumps([fid, owner]),
                        owner=owner,
                        qty=qty,
                        time=stamp,
                        exchange_rank=ranks.get(fid),
                    )
                )
            simultaneous[symbol, stamp][fid] = ranks.get(fid)
        payments = defaultdict(list)
        for row in income.values():
            payments[row['symbol']].append(row)
        # The funding source supplies both ranks and settlement terms. Per-order
        # allocation_seq orders executions, but cannot place the payment among them.
        updates = []
        unresolved = False
        payment_ranks = set()
        for key, row in income.items():
            tied = simultaneous.get((row['symbol'], row['time']))
            if not tied:
                continue
            known = {fid: rank for fid, rank in tied.items() if rank is not None}
            values = set(known.values())
            rank = row.get('exchange_rank')
            if len(values) != len(known) or rank in values:
                return False
            if rank is not None:
                identity = row['symbol'], row['time'], rank
                if identity in payment_ranks:
                    return False
                payment_ranks.add(identity)
            last = {}
            for fid, value in known.items():
                oid = fills[fid]['oid']
                if oid in last and value <= last[oid]:
                    return False
                last[oid] = value
            unresolved = True
            if partial.get(key) != known and (key not in pinned or pinned[key]['fill_ranks'] != known):
                updates.append(dict(kind='funding_notice', symbol=row['symbol'], income=row, partial_ranks=known))
        if unresolved:
            if updates:
                post(updates)
            return False
        pending, notices = [], []
        for symbol, rows in payments.items():
            result = attribute(
                adapter.scope['account'], symbol, {}, by_symbol[symbol], rows, verify_position=True
            )
            if not result['all_attributed']:
                return False
            for row in rows:
                key = symbol, row['id']
                order = simultaneous[symbol, row['time']]
                allocations = result['allocations'][row['id']]
                positions = result['positions'][row['id']]
                prior = pinned.get(key)
                if prior and not _extends(prior, order, positions, allocations):
                    return False
                if key in booked and prior['fill_ranks'] == order:
                    continue
                event = dict(
                    kind='funding',
                    symbol=symbol,
                    income=row,
                    allocations=allocations,
                    positions=positions,
                    amount=str(-Decimal(row['amount'])),
                    fill_ranks=order,
                )
                if key not in booked:
                    pending.append(event)
                if not prior or prior['fill_ranks'] != order:
                    notices.append(dict(event, kind='funding_notice'))
    except (ConnectionError, TimeoutError, ValueError, InvalidOperation, KeyError):
        return False
    if wallet != account.cash - sum(Decimal(e['amount']) for e in pending):
        # A stale wallet cannot erase an already verified but unposted obligation.
        if notices:
            post(notices)
        return False
    # Append proof-only revisions for settled payments, never a second cash movement.
    batch = [e for e in notices if (e['symbol'], e['income']['id']) in booked] + pending
    if batch:
        post(sorted(batch, key=lambda e: (e['income']['time'], e['symbol'], e['income']['id'])))
        if adapter._wallet is not None:
            observe(())
    return True
