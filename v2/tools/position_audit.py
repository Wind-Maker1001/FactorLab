"""Read-only USD-M one-way position evidence for a single-writer Portfolio."""
from decimal import Decimal
from fractions import Fraction

from fl2.usdm import Futures


def compare(pool, rows, *, venue_time, report_tail, venue_unit, symbols=()):
    """Compare same-Exchange facts, not independent wall-clock snapshots.

    rows: symbol, positionSide=BOTH, signed positionAmt in venue units.
    venue_unit is base quantity per reported unit. symbols additionally requests
    explicit evidence even if neither source lists the symbol. Delta is venue
    minus local in lots. A match is not an order or cash reconciliation.
    """
    result = dict(matched=False, local_time=pool.time, venue_time=venue_time,
                  local_cursor=pool.remote_cursor, report_tail=report_tail)
    if pool.asset != 'perp' or pool.market is not Futures:
        return dict(result, reason='expected USD-M pool')
    if (type(venue_time) is not int or venue_time < 0 or venue_time != pool.time
            or type(report_tail) is not int or report_tail != pool.remote_cursor):
        return dict(result, reason='incomparable observation cut')
    if type(venue_unit) not in (Decimal, int, str):
        return dict(result, reason='missing or invalid venue unit')
    try:
        scale = Fraction(Decimal(venue_unit)) / Fraction(pool.market.unit)
    except (ArithmeticError, ValueError):
        return dict(result, reason='invalid venue unit')
    if scale <= 0:
        return dict(result, reason='nonpositive venue unit')
    venue = {}
    for row in rows:
        symbol = row['symbol']
        if not isinstance(symbol, str) or not symbol or symbol in venue:
            return dict(result, reason='invalid or duplicate venue symbol')
        if row.get('positionSide') != 'BOTH':
            return dict(result, reason='one-way BOTH required', symbol=symbol)
        value = row.get('positionAmt')
        if type(value) not in (Decimal, int, str):
            return dict(result, reason='missing or invalid venue quantity', symbol=symbol)
        try:
            lots = Fraction(Decimal(value)) * scale
        except (ArithmeticError, ValueError):
            return dict(result, reason='invalid venue quantity', symbol=symbol)
        if lots.denominator != 1:
            return dict(result, reason='nonintegral venue lots', symbol=symbol)
        venue[symbol] = int(lots)
    positions = {}
    for symbol in sorted(pool.positions.keys() | venue.keys() | set(symbols)):
        local = pool.position(symbol) if pool.positions.get(symbol) else None
        remote = venue.get(symbol)
        delta = None if local is None or remote is None else remote - local
        if local is None:
            status = 'missing_both' if remote is None else 'venue_only'
        elif remote is None:
            status = 'local_only'
        elif local * remote < 0:
            status = 'opposite_direction'
        else:
            status = 'different' if delta else 'equal'
        positions[symbol] = dict(local_lots=local, venue_lots=remote, delta_lots=delta, status=status)
    if not positions:
        return dict(result, reason='no position evidence')
    return dict(result, matched=all(r['status']=='equal' for r in positions.values()),
                lot_size=str(pool.market.unit), venue_unit=str(venue_unit), positions=positions)


def inspect_portfolio(portfolio, *, symbols=()):
    """Capture the local Exchange clock, prefix and explicit position rows in one read."""
    rows = portfolio.venue.db.execute('''
        SELECT clock.time, tail.seq, p.symbol, p.lots FROM clock
        CROSS JOIN (SELECT coalesce(max(seq),0) AS seq FROM reports) AS tail
        LEFT JOIN positions AS p ON 1
    ''').fetchall()
    time, tail = rows[0][:2]
    positions = [dict(symbol=s, positionSide='BOTH', positionAmt=n)
                 for _, _, s, n in rows if s is not None]
    return compare(portfolio.account, positions, venue_time=time, report_tail=tail,
                   venue_unit=portfolio.venue.protocol.unit, symbols=symbols)
