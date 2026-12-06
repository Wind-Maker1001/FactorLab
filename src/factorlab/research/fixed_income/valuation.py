"""Yield valuation uses explicit time basis independent of coupon accrual."""
from dataclasses import dataclass
from math import exp, log1p, fsum

from .contracts import accrued_interest, cashflows, check_settlement, number, year_fraction


@dataclass(frozen=True)
class YieldConvention:
    """Annual nominal decimal yield, compounded frequency times; positive base only."""
    frequency: int
    day_count: str

    def __post_init__(self):
        if type(self.frequency) is not int or self.frequency not in {1, 2, 4, 12}:
            raise ValueError('yield frequency must be 1, 2, 4 or 12')
        if self.day_count not in {'ACT/365F', 'ACT/360', '30E/360'}:
            raise ValueError('yield time basis must be ACT/365F, ACT/360 or 30E/360')


def yield_metrics(bond, settlement, annual_yield, convention):
    """Prices per 100 face; convexity years²; DV01 money loss per +1 bp (tangent)."""
    check_settlement(bond, settlement)
    y = number(annual_yield, 'yield')
    m = convention.frequency
    if y <= -m:
        raise ValueError('yield must exceed minus compounding frequency')
    rows = []
    for flow in cashflows(bond):
        if flow.payment_date > settlement:
            t = year_fraction(settlement, flow.payment_date, convention.day_count)
            pv = flow.amount * exp(-m*t*log1p(y/m))
            rows.append((t, pv))
    amount = fsum(pv for _, pv in rows)
    accrued = accrued_interest(bond, settlement)
    if not rows:
        return dict(dirty_price=0.0, clean_price=0.0, accrued_interest=accrued,
                    macaulay_duration=None, modified_duration=None, convexity=None, dv01=0.0)
    macaulay = fsum(t*pv for t, pv in rows)/amount
    modified = macaulay/(1+y/m)
    convexity = fsum(t*(t+1/m)*pv for t, pv in rows)/amount/(1+y/m)**2
    return dict(dirty_price=amount/bond.face*100, clean_price=(amount-accrued)/bond.face*100,
                accrued_interest=accrued, macaulay_duration=macaulay, modified_duration=modified,
                convexity=convexity, dv01=amount*modified*1e-4)


def yield_from_price(bond, settlement, price, convention, *, price_type='clean',
                     bracket=(-0.5, 1.0), xtol=1e-12, maxiter=100):
    """Brent solve in an explicitly supplied feasible bracket; no silent widening."""
    from scipy.optimize import brentq
    check_settlement(bond, settlement)
    number(price, 'price')
    if price_type not in {'clean', 'dirty'}:
        raise ValueError('price_type must be clean or dirty')
    target = price + (accrued_interest(bond, settlement)/bond.face*100 if price_type == 'clean' else 0)
    if target <= 0 or not any(f.payment_date > settlement for f in cashflows(bond)):
        raise ValueError('YTM requires positive dirty price and future cashflows')
    if not any(f.amount > 0 and f.payment_date > settlement and
               year_fraction(settlement, f.payment_date, convention.day_count) > 0
               for f in cashflows(bond)):
        raise ValueError('YTM is unidentifiable when all positive cashflows have zero discount time')
    low, high = bracket
    number(low, 'lower yield'); number(high, 'upper yield')
    number(xtol, 'xtol', positive=True)
    if low <= -convention.frequency or high <= low or type(maxiter) is not int or maxiter < 1:
        raise ValueError('invalid solver domain or iteration limit')
    def residual(y):
        return yield_metrics(bond, settlement, y, convention)['dirty_price'] - target
    try:
        return brentq(residual, low, high, xtol=xtol, maxiter=maxiter)
    except (ValueError, RuntimeError, OverflowError) as error:
        raise ValueError('YTM solve failed in declared bracket: ' + str(error)) from error


def curve_price(bond, settlement, curve):
    """Conditional settlement PV, using DF(payment)/DF(settlement)."""
    check_settlement(bond, settlement)
    if bond.currency != curve.currency or settlement < curve.as_of.date():
        raise ValueError('curve currency/time incompatible with settlement')
    denominator = curve.discount_date(settlement)
    amount = fsum(f.amount*curve.discount_date(f.payment_date)/denominator
                  for f in cashflows(bond) if f.payment_date > settlement)
    accrued = accrued_interest(bond, settlement)
    return dict(dirty_price=amount/bond.face*100, clean_price=(amount-accrued)/bond.face*100,
                accrued_interest=accrued, present_value=amount)
