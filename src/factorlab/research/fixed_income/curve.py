"""Log-linear discount curves; interpolated values are model estimates, not trades."""
from bisect import bisect_left
from dataclasses import dataclass, replace
from datetime import datetime
from math import exp, log, log1p, isfinite

from .contracts import number, year_fraction


def discount_from_rate(rate, time, compounding, frequency=None):
    number(rate, 'rate'); number(time, 'time')
    if time < 0:
        raise ValueError('negative time')
    if compounding == 'continuous':
        return exp(-rate*time)
    if compounding == 'simple':
        if 1+rate*time <= 0:
            raise ValueError('nonpositive simple discount denominator')
        return 1/(1+rate*time)
    if compounding == 'periodic' and type(frequency) is int and frequency > 0:
        if rate <= -frequency:
            raise ValueError('nonpositive periodic compounding base')
        return exp(-frequency*time*log1p(rate/frequency))
    raise ValueError('unsupported rate convention')


def rate_from_discount(df, time, compounding, frequency=None):
    number(df, 'discount', positive=True); number(time, 'time', positive=True)
    if compounding == 'continuous':
        return -log(df)/time
    if compounding == 'simple':
        return (1/df-1)/time
    if compounding == 'periodic' and type(frequency) is int and frequency > 0:
        from math import expm1
        return frequency*expm1(-log(df)/(frequency*time))
    raise ValueError('unsupported rate convention')


@dataclass(frozen=True)
class DiscountCurve:
    """Times in ACT/365F years from as_of date; anchor DF(0)=1; no extrapolation."""
    identity: str
    as_of: datetime
    built_at: datetime
    source: str
    currency: str
    instruments: tuple[str, ...]
    quote_convention: str
    times: tuple[float, ...]
    discounts: tuple[float, ...]
    qualification: str
    interpolation: str = 'log_linear_discount'
    extrapolation: str = 'reject'

    def __post_init__(self):
        if not all((self.identity, self.source, self.quote_convention)):
            raise ValueError('curve identity/source/quote convention required')
        if self.as_of.utcoffset() is None or self.built_at.utcoffset() is None or self.built_at < self.as_of:
            raise ValueError('timezone-aware curve timestamps ordered as_of <= built_at required')
        if len(self.currency) != 3 or not self.currency.isupper():
            raise ValueError('explicit uppercase curve currency required')
        if self.qualification not in {'CONTROLLED', 'QUALIFIED_MARKET'}:
            raise ValueError('incomplete quotes cannot define a market curve')
        if self.interpolation != 'log_linear_discount' or self.extrapolation != 'reject':
            raise ValueError('unsupported interpolation/extrapolation')
        if len(self.times) < 2 or len(self.times) != len(self.discounts):
            raise ValueError('at least anchor and one matching curve node required')
        if len(self.instruments) != len(self.times)-1 or len(set(self.instruments)) != len(self.instruments) or not all(self.instruments):
            raise ValueError('unique instrument identity per non-anchor node required')
        if self.times[0] != 0 or self.discounts[0] != 1:
            raise ValueError('curve must anchor at DF(0)=1')
        for t, df in zip(self.times, self.discounts):
            number(t, 'time'); number(df, 'discount', positive=True)
        if any(a >= b for a, b in zip(self.times, self.times[1:])):
            raise ValueError('curve times must increase strictly')

    def discount(self, time):
        number(time, 'time')
        if not 0 <= time <= self.times[-1]:
            raise ValueError('curve extrapolation is forbidden')
        i = bisect_left(self.times, time)
        if self.times[i] == time:
            return self.discounts[i]
        w = (time-self.times[i-1])/(self.times[i]-self.times[i-1])
        return exp((1-w)*log(self.discounts[i-1])+w*log(self.discounts[i]))

    def discount_date(self, day):
        return self.discount(year_fraction(self.as_of.date(), day, 'ACT/365F'))

    def zero_rate(self, time, *, compounding, frequency=None):
        return rate_from_discount(self.discount(time), time, compounding, frequency)

    def forward_rate(self, start, end, *, compounding, frequency=None):
        if end <= start:
            raise ValueError('forward end must exceed start')
        return rate_from_discount(self.discount(end)/self.discount(start), end-start,
                                  compounding, frequency)

    def shock(self, node_shifts, *, identity):
        """Add decimal continuously-compounded zero shifts at every non-anchor node."""
        if len(node_shifts) != len(self.times)-1:
            raise ValueError('one zero shift per non-anchor node required')
        for shift in node_shifts:
            number(shift, 'zero shift')
        return replace(self, identity=identity, discounts=(1.0,) + tuple(
            df*exp(-shift*t) for df, t, shift in zip(self.discounts[1:], self.times[1:], node_shifts)),
            qualification='CONTROLLED', source=self.source + ':SCENARIO:' + self.identity)

    def parallel(self, shift):
        return self.shock((shift,)*(len(self.times)-1), identity=self.identity+':parallel')

    def twist(self, short_shift, long_shift):
        """Linear zero-rate twist between first and last quoted tenors."""
        number(short_shift, 'short shift'); number(long_shift, 'long shift')
        left, right = self.times[1], self.times[-1]
        if left == right:
            raise ValueError('twist requires at least two non-anchor tenors')
        return self.shock(tuple(short_shift+(long_shift-short_shift)*(t-left)/(right-left)
                               for t in self.times[1:]), identity=self.identity+':twist')


def curve_from_quotes(*, quotes, quote_type, compounding, frequency=None, **metadata):
    """Homogeneous qualified DF/zero quotes, times already mapped to ACT/365F."""
    if quote_type not in {'discount', 'zero'} or not quotes:
        raise ValueError('only complete discount/zero quotes supported here')
    if quote_type == 'discount' and (compounding != 'discount_factor' or frequency is not None):
        raise ValueError('discount quotes require discount_factor convention')
    times, discounts, instruments = [0.0], [1.0], []
    for q in quotes:
        if set(q) != {'instrument', 'time', 'value'}:
            raise ValueError('instrument, time, value required per quote')
        number(q['time'], 'quote time', positive=True)
        number(q['value'], 'quote')
        times.append(q['time']); instruments.append(q['instrument'])
        discounts.append(q['value'] if quote_type == 'discount' else
                         discount_from_rate(q['value'], q['time'], compounding, frequency))
    return DiscountCurve(times=tuple(times), discounts=tuple(discounts), instruments=tuple(instruments),
        quote_convention=f'{quote_type}:{compounding}:{frequency}', **metadata)


def bootstrap(*, instruments, **metadata):
    """Spot-start deposits or regular par coupons on ACT/365F tenor grid.

    Every earlier coupon tenor must already be a calibrated node; no implicit
    settlement lag, stubs, calendars, instrument mixing or interpolated calibration.
    """
    if not instruments:
        raise ValueError('bootstrap instruments required')
    times, discounts, ids = [0.0], [1.0], []
    for item in instruments:
        kind = item['kind']
        required = ({'identity', 'kind', 'time', 'rate', 'accrual'} if kind == 'deposit'
                    else {'identity', 'kind', 'time', 'rate', 'frequency'} if kind == 'par'
                    else set())
        if not required or set(item) != required:
            raise ValueError('unsupported/incomplete bootstrap instrument')
        t = number(item['time'], 'maturity', positive=True)
        rate = number(item['rate'], 'rate')
        if t <= times[-1]:
            raise ValueError('bootstrap maturities must increase')
        if kind == 'deposit':
            accrual = number(item['accrual'], 'deposit accrual', positive=True)
            denominator = 1+rate*accrual
            if denominator <= 0:
                raise ValueError('infeasible deposit rate')
            df = 1/denominator
        else:
            m = item['frequency']
            if type(m) is not int or m not in {1, 2, 4, 12} or abs(t*m-round(t*m)) > 1e-10:
                raise ValueError('par quote requires regular exact tenor grid')
            coupon = rate/m
            previous = []
            for j in range(1, round(t*m)):
                matches = [d for s, d in zip(times, discounts) if abs(s-j/m) < 1e-10]
                if not matches:
                    raise ValueError('missing earlier coupon node; bootstrap would be underdetermined')
                previous.append(matches[0])
            if 1+coupon <= 0:
                raise ValueError('infeasible par coupon')
            df = (1-coupon*sum(previous))/(1+coupon)
        if not isfinite(df) or df <= 0:
            raise ValueError('bootstrap produced nonpositive discount')
        times.append(t); discounts.append(df); ids.append(item['identity'])
    return DiscountCurve(times=tuple(times), discounts=tuple(discounts), instruments=tuple(ids),
                         quote_convention='spot_start_deposit_simple_or_regular_par', **metadata)
