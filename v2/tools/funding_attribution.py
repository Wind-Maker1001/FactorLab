"""Read-only attribution of signed official USD-M income, not a coverage or wallet audit."""
from collections import defaultdict
from decimal import Decimal
from itertools import groupby

from fl2.amounts import split


def _parts(value):
    if type(value) not in (Decimal, str, int):
        raise ValueError('exact decimal required')
    x = Decimal(value)
    if not x.is_finite():
        raise ValueError('finite decimal required')
    sign, digits, exponent = x.as_tuple()
    if not x:
        return 0, 0
    # Formatting zeros are not finer settlement units. Decimal.normalize rounds
    # under the active context, so strip them directly from the coefficient.
    end = len(digits)
    while digits[end-1] == 0:
        end -= 1
    return (-1 if sign else 1) * int(''.join(map(str, digits[:end]))), exponent + len(digits) - end


def _text(units, exponent):
    return format(Decimal((int(units < 0), tuple(map(int, str(abs(units)))), exponent)), 'f')


def attribute(account, symbol, opening, fills, payments, *, verify_position=False):
    """One account/symbol, complete confirmed native inventory before the input window.

    opening maps owner to signed quantity; fills carry owner, signed qty and unique
    allocation id. Payments carry official signed income as amount and asset. Both
    carry account, symbol, id, time (UTC ms). Optional exchange_rank is evidence
    of a common external ordering within a timestamp, never a trade ID, receipt
    order or local seq. Positive income is a credit. Totals cover attributed rows only.
    """
    def unique(rows):
        seen = {}
        for r in rows:
            if (r['account'] != account or r['symbol'] != symbol or type(r['time']) is not int
                    or not isinstance(r['id'], str) or not r['id']):
                raise ValueError('invalid funding scope or identity')
            if seen.setdefault(r['id'], r) != r:
                raise ValueError('conflicting event identity')
        return sorted(seen.values(), key=lambda r: (r['time'], r['id']))

    fills, payments = unique(fills), unique(payments)
    quantities = [_parts(q) for q in opening.values()] + [_parts(f['qty']) for f in fills]
    precision = min((e for _, e in quantities), default=0)
    def lots(value):
        n, e = _parts(value)
        return n * 10**(e-precision)

    inventory = defaultdict(int, {k: lots(q) for k, q in opening.items()})
    totals = dict.fromkeys(inventory, 0)
    for f in fills:
        totals[f['owner']] = 0
    scale = min([-8] + [_parts(p['amount'])[1] for p in payments])
    results, missing, positions = {}, {}, {}
    i = 0
    for stamp, group in groupby(payments, key=lambda p: p['time']):
        while i < len(fills) and fills[i]['time'] < stamp:
            f = fills[i]
            inventory[f['owner']] += lots(f['qty'])
            i += 1
        j = i
        while j < len(fills) and fills[j]['time'] == stamp:
            j += 1
        for p in group:
            key = p['id']
            if p['asset'] != 'USDT':
                missing[key] = 'unsupported settlement asset'
                continue
            held = inventory.copy()
            rank = p.get('exchange_rank')
            for f in fills[i:j]:
                other = f.get('exchange_rank')
                if type(rank) is not int or type(other) is not int or rank == other:
                    missing[key] = 'ambiguous simultaneous fill'
                    break
                if other < rank:
                    held[f['owner']] += lots(f['qty'])
            if key in missing:
                continue
            if verify_position and sum(held.values()) != lots(p['position']):
                missing[key] = 'settlement position mismatch'
                continue
            weights = {k: abs(q) for k, q in held.items() if q}
            if not weights or min(held.values()) < 0 < max(held.values()):
                missing[key] = 'no same-direction inventory'
                continue
            if verify_position:
                positions[key] = {k: _text(q, precision) for k, q in held.items() if q}
            n, exponent = _parts(p['amount'])
            unit = min(-8, exponent)
            shares = split(n * 10**(exponent-unit), weights)
            results[key] = {k: _text(shares.get(k, 0), unit) for k in sorted(weights)}
            for k, amount in shares.items():
                totals[k] += amount * 10**(unit-scale)
    return dict(**(dict(positions=positions) if verify_position else {}), all_attributed=bool(payments) and not missing, allocations=results,
                unattributed=missing, totals={k: _text(v, scale) for k, v in totals.items()})
