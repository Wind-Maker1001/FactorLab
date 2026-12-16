"""Local USD-M funding receipts only, not a wallet or trading admission check."""
import json
from fractions import Fraction

from fl2.quotes import number
from fl2.usdm import Futures


def _receipts(rows):
    previous = 0
    for seq, body in rows:
        event = json.loads(body)
        if seq is None:
            seq = event['seq']
        if type(seq) is not int or seq <= previous:
            raise ValueError('invalid or repeated funding report sequence')
        previous = seq
        symbol, stamp = event['symbol'], event['time']
        if not isinstance(symbol, str) or not symbol or type(stamp) is not int:
            raise ValueError('invalid funding symbol or time')
        amount = Fraction(number(event['amount'], 'funding amount')) * 100
        if amount.denominator != 1:
            raise ValueError('expected whole funding cents')
        yield seq, (symbol, stamp, int(amount))


def _money(cents):
    whole, part = divmod(abs(cents), 100)
    return f"{'-' if cents < 0 else ''}{whole}.{part:02d}"


def _detail(fact):
    if fact is not None:
        return dict(symbol=fact[0], time=fact[1], amount=_money(fact[2]))


def _external(portfolio, result):
    # Exchange notices are independent of the journal, not a lifetime income proof.
    groups = {}
    for db, query, source in (
        (portfolio.venue.db, "SELECT seq,body FROM reports WHERE json_extract(body,'$.kind')='funding_notice' ORDER BY seq", True),
        (portfolio.db, "SELECT NULL,body FROM events WHERE json_extract(body,'$.kind') IN ('funding_notice','funding') ORDER BY seq", False),
    ):
        for seq, body in db.execute(query):
            event = json.loads(body)
            income = event['income']
            key = income['symbol'], income['id']
            group = groups.setdefault(key, dict(raw=[], receipts=[], proofs=[], unresolved=[], postings=[]))
            if source:
                group['raw'].append(dict(event, seq=seq))
            elif event['kind'] == 'funding':
                group['postings'].append(event)
            elif 'partial_ranks' in event:
                group['unresolved'].append(event)
            elif 'fill_ranks' in event:
                group['proofs'].append(event)
            else:
                group['receipts'].append(event)

    details = []
    differences = []
    local = venue = 0
    for (symbol, identity), group in sorted(groups.items()):
        raw, postings = group['raw'], group['postings']
        events = [e for batch in group.values() for e in batch]
        income = events[0]['income']
        debit = -_units(income['amount'])
        booked = sum(_units(e['amount']) for e in postings)
        local += booked
        if raw:
            venue += debit
        item = dict(symbol=symbol, id=identity, **{k: len(v) for k, v in group.items()},
                    local_amount=_exact(booked), venue_amount=_exact(debit) if raw else None)
        details.append(item)
        if any(e['income'] != income for e in events) or any(
            e['symbol'] != symbol or _units(e['amount']) != debit
            for e in postings + group['proofs']
        ):
            kind = 'conflict'
        elif len(postings) > 1:
            kind = 'duplicate_posting'
        elif not raw:
            kind = 'no_independent_notice'
        elif not postings:
            kind = 'missing_local'
        elif [e['seq'] for e in group['receipts']] != [e['seq'] for e in raw]:
            kind = 'notice_sequence_mismatch'
        elif [e['delivery'] for e in group['receipts']] != [e['delivery'] for e in raw]:
            kind = 'notice_delivery_mismatch'
        else:
            continue
        differences.append(dict(item, kind=kind))
    result.update(scope='external funding notices vs postings only', details=details,
                  local_count=sum(d['postings'] for d in details),
                  venue_count=sum(bool(d['raw']) for d in details),
                  local_amount=_exact(local), venue_amount=_exact(venue),
                  delta=_exact(local - venue), differences=differences)
    if not details:
        return dict(result, reason='no funding evidence')
    if not result['venue_count']:
        return dict(result, reason='no independent funding notices')
    return dict(result, matched=not differences)


def _units(amount):
    units = Fraction(amount) * 100_000_000
    if units.denominator != 1:
        raise ValueError('expected exact USD-M funding units')
    return units.numerator


def _exact(units):
    whole, part = divmod(abs(units), 100_000_000)
    return f"{'-' if units < 0 else ''}{whole}.{part:08d}"


def wallet_at_cut(portfolio):
    read = getattr(getattr(portfolio, '_adapter', None), 'wallet_observation', None)
    return (read and read(portfolio)) or dict(status='unchecked')


def inspect_portfolio(portfolio):
    """Compare raw reports and journal entries on the same single-writer Exchange.

    Positive funding is a debit. Delta is local minus venue; a negative delta
    means less charged locally. No recovery, checkpoint, or order operations.
    """
    pool, venue = portfolio.account, portfolio.venue
    if pool.asset != 'perp' or pool.market is not Futures:
        raise ValueError('USD-M portfolio required')
    result = dict(scope='funding reports only', matched=False, local_time=pool.time,
                  venue_time=venue.time, local_cursor=pool.remote_cursor, report_tail=venue.report_tail)
    result['wallet'] = dict(status='unchecked')
    if pool.time < 0 or pool.time != result['venue_time'] or pool.remote_cursor != result['report_tail']:
        return dict(result, reason='incomparable observation cut')
    opening, = portfolio.db.execute('SELECT body FROM events ORDER BY seq LIMIT 1').fetchone()
    if 'adapter_scope' in json.loads(opening):
        result['wallet'] = (portfolio.wallet.copy() if hasattr(portfolio, 'wallet')
                            else wallet_at_cut(portfolio))
        return _external(portfolio, result)
    # Use the stored source, not the transport being audited. Both streams are
    # already ordered by journal insertion, including across checkpoints.
    source = _receipts(venue.db.execute(
        "SELECT seq,body FROM reports WHERE json_extract(body,'$.kind')='funding' ORDER BY seq"))
    journal = _receipts(portfolio.db.execute(
        "SELECT NULL,body FROM events WHERE json_extract(body,'$.kind')='funding' ORDER BY seq"))
    remote = next(source, None)
    local = next(journal, None)
    differences = []
    local_sum = venue_sum = local_count = venue_count = 0
    while remote or local:
        seq = min(item[0] for item in (remote, local) if item)
        a = b = None
        if remote and remote[0] == seq:
            a = remote[1]
            venue_sum += a[2]
            venue_count += 1
            remote = next(source, None)
        if local and local[0] == seq:
            b = local[1]
            local_sum += b[2]
            local_count += 1
            local = next(journal, None)
        if a != b:
            kind = 'missing_local' if b is None else 'extra_local' if a is None else 'conflict'
            differences.append(dict(seq=seq, kind=kind, venue=_detail(a), local=_detail(b)))
    result.update(local_count=local_count, venue_count=venue_count, local_amount=_money(local_sum),
                  venue_amount=_money(venue_sum), delta=_money(local_sum-venue_sum), differences=differences)
    if not local_count and not venue_count:
        return dict(result, reason='no funding evidence')
    return dict(result, matched=not differences)
