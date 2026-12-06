"""Decimal-only unit conversions; inverse PnL is in the base asset."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_DOWN
from fractions import Fraction

from .contracts import EconomicTerms, QuantityUnit, decimal


ZERO = Decimal(0)


def _price(price: Decimal) -> Decimal:
    if decimal(price) <= 0:
        raise ValueError("positive price required")
    return price


def native_to_base(quantity: Decimal, price: Decimal, terms: EconomicTerms) -> Decimal:
    decimal(quantity)
    _price(price)
    if terms.quantity_unit == QuantityUnit.BASE:
        return quantity
    if terms.quantity_unit == QuantityUnit.QUOTE:
        return quantity / price
    multiplier = Decimal(terms.contract.contract_size)
    return quantity * multiplier if terms.contract.linear else quantity * multiplier / price


def base_to_native(quantity: Decimal, price: Decimal, terms: EconomicTerms) -> Decimal:
    decimal(quantity)
    _price(price)
    if terms.quantity_unit == QuantityUnit.BASE:
        return quantity
    if terms.quantity_unit == QuantityUnit.QUOTE:
        return quantity * price
    multiplier = Decimal(terms.contract.contract_size)
    return quantity / multiplier if terms.contract.linear else quantity * price / multiplier


def order_constraints(quantity: Decimal, price: Decimal, terms: EconomicTerms) -> dict:
    """Unknown filters stay unknown; arithmetic compliance is not historical qualification."""
    decimal(quantity)
    _price(price)
    return dict(quantity_on_lot=None if terms.lot_size is None else
                    round_to_increment(quantity, terms.lot_size) == quantity,
                price_on_tick=None if terms.tick_size is None else
                    round_to_increment(price, terms.tick_size) == price,
                meets_min_notional=None if terms.min_notional is None else
                    notional(quantity, price, terms) >= terms.min_notional)


def signed_exposure(quantity: Decimal, price: Decimal, terms: EconomicTerms) -> Decimal:
    return native_to_base(quantity, price, terms)


def notional(quantity: Decimal, price: Decimal, terms: EconomicTerms) -> Decimal:
    """Unsigned quote-asset notional, not a reporting-currency valuation."""
    if terms.quantity_unit == QuantityUnit.QUOTE:
        return abs(decimal(quantity))
    if terms.quantity_unit == QuantityUnit.CONTRACTS and not terms.contract.linear:
        _price(price)
        return abs(decimal(quantity)) * Decimal(terms.contract.contract_size)
    return abs(native_to_base(quantity, price, terms)) * price


def price_pnl(quantity: Decimal, entry: Decimal, exit: Decimal, terms: EconomicTerms) -> Decimal:
    """Fixed native quantity: quote PnL for linear, base PnL for inverse."""
    decimal(quantity)
    _price(entry)
    _price(exit)
    if terms.contract.linear:
        if terms.quantity_unit == QuantityUnit.QUOTE:
            raise ValueError("linear PnL requires fixed base or contract quantity")
        base = native_to_base(quantity, entry, terms)
        return base * (exit - entry)
    if terms.quantity_unit == QuantityUnit.BASE:
        raise ValueError("inverse PnL requires fixed quote or contract quantity")
    face = quantity * Decimal(terms.contract.contract_size) if terms.quantity_unit == QuantityUnit.CONTRACTS else quantity
    return face * (exit - entry) / (entry * exit)


def round_to_increment(value: Decimal, increment: Decimal, *, rounding: str = ROUND_DOWN) -> Decimal:
    """Round on the actual increment lattice, including non-power-of-ten ticks."""
    decimal(value)
    if decimal(increment) <= 0:
        raise ValueError("positive increment required")
    # Fraction division prevents Decimal context rounding across an integer boundary.
    ratio = Fraction(value) / Fraction(increment)
    sign = -1 if ratio < 0 else 1
    whole, remainder = divmod(abs(ratio.numerator), ratio.denominator)
    from decimal import (ROUND_UP, ROUND_FLOOR, ROUND_CEILING, ROUND_HALF_UP,
                         ROUND_HALF_DOWN, ROUND_HALF_EVEN, ROUND_05UP, localcontext)
    modes = {ROUND_DOWN, ROUND_UP, ROUND_FLOOR, ROUND_CEILING,
             ROUND_HALF_UP, ROUND_HALF_DOWN, ROUND_HALF_EVEN, ROUND_05UP}
    if rounding not in modes:
        raise ValueError("unsupported rounding mode")
    twice = 2 * remainder
    bump = remainder != 0 and (
        rounding == ROUND_UP
        or (rounding == ROUND_FLOOR and sign < 0)
        or (rounding == ROUND_CEILING and sign > 0)
        or (rounding == ROUND_05UP and whole % 10 in (0, 5))
        or (rounding in {ROUND_HALF_UP, ROUND_HALF_DOWN, ROUND_HALF_EVEN}
            and (twice > ratio.denominator or (twice == ratio.denominator
                 and (rounding == ROUND_HALF_UP or (rounding == ROUND_HALF_EVEN and whole % 2 == 1))))))
    steps = Decimal(sign * (whole + int(bump)))
    with localcontext() as ctx:
        ctx.prec = len(steps.as_tuple().digits) + len(increment.as_tuple().digits) + 2
        return steps * increment


@dataclass(frozen=True)
class NormalizedQuantity:
    base: Decimal | None
    quote: Decimal | None
    base_asset: str
    quote_asset: str
    qualified: bool
    reason: str | None = None


def normalize_market_quantity(quantity: Decimal, price: Decimal | None, terms: EconomicTerms,
                              *, at: datetime, known_at: datetime | None = None) -> NormalizedQuantity:
    """One volume/OI observation; no raw cross-contract aggregation is defined."""
    if decimal(quantity) < 0:
        raise ValueError("volume/open interest cannot be negative")
    c = terms.contract
    if not terms.qualifies(at, known_at=known_at):
        return NormalizedQuantity(None, None, c.base_asset, c.quote_asset, False, "unverified historical terms")
    if price is None:
        return NormalizedQuantity(None, None, c.base_asset, c.quote_asset, False, "missing conversion price")
    return NormalizedQuantity(native_to_base(quantity, price, terms), notional(quantity, price, terms),
                              c.base_asset, c.quote_asset, True)
