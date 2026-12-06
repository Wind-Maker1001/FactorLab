"""Explicit scheduled-cashflow contracts; rates are decimal annual rates."""
from bisect import bisect_left, bisect_right
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from math import isfinite


def number(value, name, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError(f'{name} must be finite numeric')
    if positive and value <= 0:
        raise ValueError(f'{name} must be positive')
    return float(value)


@dataclass(frozen=True)
class PaymentCalendar:
    """Complete declared business-date set over inclusive coverage, not observations."""
    identity: str
    start: date
    end: date
    business_dates: tuple[date, ...]

    def __post_init__(self):
        if not self.identity or self.start > self.end or not self.business_dates:
            raise ValueError('calendar identity, coverage and business dates required')
        if tuple(sorted(set(self.business_dates))) != self.business_dates:
            raise ValueError('business dates must be unique and ordered')
        if self.business_dates[0] < self.start or self.business_dates[-1] > self.end:
            raise ValueError('business dates outside calendar coverage')

    @classmethod
    def from_trading_calendar(cls, identity, start, end, calendar):
        """Caller must establish that sessions are complete payment-business dates."""
        return cls(identity, start, end, tuple(x.date() for x in calendar.dates))

    def adjust(self, day, convention):
        if not self.start <= day <= self.end:
            raise ValueError('payment date outside calendar coverage')
        if convention not in {'unadjusted', 'following', 'modified_following', 'preceding'}:
            raise ValueError('unsupported business-day convention')
        if convention == 'unadjusted':
            return day
        i = bisect_left(self.business_dates, day)
        if i < len(self.business_dates) and self.business_dates[i] == day:
            return day
        if convention in {'following', 'modified_following'}:
            if i == len(self.business_dates):
                month_end = date(day.year, day.month, monthrange(day.year, day.month)[1])
                if convention != 'modified_following' or self.end < month_end:
                    raise ValueError('no following business date in calendar')
            else:
                following = self.business_dates[i]
                if convention == 'following' or (following.year, following.month) == (day.year, day.month):
                    return following
        i = bisect_right(self.business_dates, day) - 1
        if i < 0:
            raise ValueError('no preceding business date in calendar')
        return self.business_dates[i]


def shift_months(anchor, months, end_of_month):
    serial = anchor.year * 12 + anchor.month - 1 + months
    year, month = divmod(serial, 12)
    last = monthrange(year, month + 1)[1]
    day = last if end_of_month else min(anchor.day, last)
    return date(year, month + 1, day)


def year_fraction(start, end, convention, *, reference=None, frequency=None):
    """30E/360 is Eurobond (not ISDA); ICMA requires one regular reference period."""
    if start > end:
        raise ValueError('reversed accrual dates')
    if convention == 'ACT/365F':
        return (end - start).days / 365
    if convention == 'ACT/360':
        return (end - start).days / 360
    if convention == '30E/360':
        return ((end.year-start.year)*360 + (end.month-start.month)*30
                + min(end.day, 30)-min(start.day, 30)) / 360
    if convention == 'ACT/ACT ICMA':
        if reference is None or frequency not in {1, 2, 4, 12}:
            raise ValueError('ICMA requires a regular reference period and frequency')
        left, right = reference
        if not left <= start <= end <= right or left == right:
            raise ValueError('ICMA dates outside reference period')
        return (end-start).days / ((right-left).days * frequency)
    raise ValueError('unsupported day count')


@dataclass(frozen=True)
class Bond:
    """Bullet fixed or zero bond; settlement-date payments are excluded (ex-payment)."""
    identity: str
    currency: str
    face: float
    coupon: float
    frequency: int
    issue: date
    maturity: date
    day_count: str
    calendar: PaymentCalendar
    adjustment: str = 'unadjusted'
    end_of_month: bool = False
    kind: str = 'fixed'

    def __post_init__(self):
        number(self.face, 'face', positive=True)
        number(self.coupon, 'coupon')
        if not self.identity or len(self.currency) != 3 or not self.currency.isupper():
            raise ValueError('bond identity and uppercase three-letter currency required')
        if self.kind not in {'fixed', 'zero'}:
            raise ValueError('only fixed and zero bullet bonds supported')
        if self.issue >= self.maturity or self.coupon < 0:
            raise ValueError('invalid bond dates or coupon')
        if self.kind == 'zero':
            if self.coupon != 0 or self.frequency != 0:
                raise ValueError('zero bond requires zero coupon and frequency')
            if self.day_count == 'ACT/ACT ICMA':
                raise ValueError('zero bond has no ICMA reference coupon period')
        elif type(self.frequency) is not int or self.frequency not in {1, 2, 4, 12}:
            raise ValueError('supported fixed coupon frequencies: 1, 2, 4, 12')
        if self.day_count not in {'ACT/365F', 'ACT/360', '30E/360', 'ACT/ACT ICMA'}:
            raise ValueError('unsupported day count')
        if self.end_of_month and self.maturity.day != monthrange(self.maturity.year, self.maturity.month)[1]:
            raise ValueError('end-of-month schedule requires month-end maturity')
        self.calendar.adjust(self.maturity, self.adjustment)
        self.periods()

    def periods(self):
        if self.kind == 'zero':
            return ((self.issue, self.maturity),)
        step, dates, i = 12 // self.frequency, [self.maturity], 1
        while dates[-1] > self.issue:
            dates.append(shift_months(self.maturity, -step*i, self.end_of_month))
            i += 1
        if dates[-1] != self.issue:
            raise ValueError('irregular first/last coupon periods are unsupported')
        dates.reverse()
        return tuple(zip(dates[:-1], dates[1:]))


@dataclass(frozen=True)
class Cashflow:
    bond_id: str
    currency: str
    accrual_start: date
    accrual_end: date
    payment_date: date
    coupon: float
    principal: float
    status: str = 'SCHEDULED_NOT_OBSERVED'

    @property
    def amount(self):
        return self.coupon + self.principal


def cashflows(bond):
    result = []
    for start, end in bond.periods():
        coupon = 0.0 if bond.kind == 'zero' else bond.face * bond.coupon * year_fraction(
            start, end, bond.day_count, reference=(start, end), frequency=bond.frequency)
        result.append(Cashflow(bond.identity, bond.currency, start, end,
            bond.calendar.adjust(end, bond.adjustment), coupon,
            bond.face if end == bond.maturity else 0.0))
    if any(a.payment_date >= b.payment_date for a, b in zip(result, result[1:])):
        raise ValueError('adjustment must preserve strictly increasing payment dates')
    return tuple(result)


def check_settlement(bond, settlement):
    if not bond.issue <= settlement <= bond.calendar.adjust(bond.maturity, bond.adjustment):
        raise ValueError('settlement outside bond life')


def accrued_interest(bond, settlement):
    """Money accrued; delayed unpaid coupons remain accrued until adjusted payment."""
    check_settlement(bond, settlement)
    accrued = 0.0
    for flow in cashflows(bond):
        if flow.payment_date <= settlement or settlement <= flow.accrual_start:
            continue
        end = min(settlement, flow.accrual_end)
        if bond.kind != 'zero':
            accrued += bond.face * bond.coupon * year_fraction(flow.accrual_start, end,
                bond.day_count, reference=(flow.accrual_start, flow.accrual_end), frequency=bond.frequency)
    return accrued
