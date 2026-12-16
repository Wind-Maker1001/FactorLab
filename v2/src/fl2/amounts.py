from contextlib import contextmanager
from decimal import (Context, Decimal, DivisionByZero, InvalidOperation, Overflow,
                     ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext)

D = Decimal
CENT = D('0.01')
RATE = D('0.0005')


_LEDGER = Context(prec=28, rounding=ROUND_HALF_EVEN, Emin=-999999, Emax=999999,
                  capitals=1, clamp=0, flags=[], traps=[InvalidOperation, DivisionByZero, Overflow])


@contextmanager
def ledger_context():
    # localcontext copies the template, including fresh flags and traps, for every invocation.
    with localcontext(_LEDGER):
        yield


@ledger_context()
def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def split(total, weights):
    """Hamilton allocation, ties by policy name."""
    denominator = sum(weights.values())
    shares = {k: divmod(abs(total) * w, denominator) for k, w in weights.items()}
    extra = abs(total) - sum(q for q, _ in shares.values())
    winners = sorted(shares, key=lambda k: (-shares[k][1], k))[:extra]
    return {k: (q + (k in winners)) * (-1 if total < 0 else 1)
            for k, (q, _) in shares.items() if q or k in winners}


def split_amount(value, weights):
    """Keep cent Hamilton ties; refine only as far as the amount requires."""
    if not value:
        return {}
    sign, digits, exponent = value.as_tuple()
    end = len(digits)
    while exponent < -2 and not digits[end - 1]:
        end -= 1
        exponent += 1
    unit = min(-2, exponent)
    total = int(D((sign, digits[:end], exponent - unit)))
    return {k: D(share).scaleb(unit) for k, share in split(total, weights).items()}


@ledger_context()
def settle(position, basis, qty, price):
    if qty > 0:
        return basis + qty * price, D(0)
    released = basis if qty == -position else money(basis * -qty / position)
    return basis - released, -qty * price - released
