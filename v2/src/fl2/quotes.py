"""Input contract for the stock and perpetual simulators, in whole lots."""
from decimal import Decimal, DecimalException, InvalidOperation

from .amounts import ledger_context, money


def number(value, field):
    try:
        n = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f'invalid {field}: {value!r}') from None
    if not n.is_finite():
        raise ValueError(f'non-finite {field}')
    return n


def lots(value, field='volume'):
    n = number(value, field)
    if not 0 <= n <= 2**63 - 1 or n != n.to_integral_value():
        raise ValueError(f'invalid {field}: {value!r}')
    return int(n)


@ledger_context()
def price(value, tick, field='price'):
    n = number(value, field)
    try:
        rounded = n.quantize(tick) if tick is not None else money(n * Decimal('0.999'))
    except DecimalException:
        raise ValueError(f'invalid {field}: {value!r}') from None
    if rounded <= 0:
        raise ValueError(f'non-positive {field} after rounding: {value!r}')
    return n


def settlement(value):
    if value is not None and type(value) is not int:
        raise ValueError(f'invalid settle_at: {value!r}')


def quote(row, tick=None, *, arrival=False):
    if not isinstance(row, dict):
        raise ValueError('invalid quote')
    tradable = row.get('tradable', True if arrival else None)
    if type(tradable) is not bool:
        raise ValueError('invalid tradable')
    price(row.get('price'), tick)
    if 'mark' in row:
        price(row['mark'], tick, 'mark')
    for key in ('funding', 'dividend'):
        if key in row:
            number(row[key], key)
    settlement(row.get('settle_at'))
    if 'adl' in row:
        lots(row['adl'], 'adl')
    volume = lots(row.get('volume', None if tradable else 0))
    if not arrival and 'arrival' in row:
        quote(row['arrival'], tick, arrival=True)
    return volume if tradable else 0
