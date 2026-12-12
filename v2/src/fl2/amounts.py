from decimal import Decimal, ROUND_HALF_UP

D = Decimal
CENT = D('0.01')
RATE = D('0.0005')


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


def settle(position, basis, qty, price):
    if qty > 0:
        return basis + qty * price, D(0)
    released = money(basis * -qty / position)
    return basis - released, -qty * price - released
