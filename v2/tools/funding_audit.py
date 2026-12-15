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
    if pool.time < 0 or pool.time != result['venue_time'] or pool.remote_cursor != result['report_tail']:
        return dict(result, reason='incomparable observation cut')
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
