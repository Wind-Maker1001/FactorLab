from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from math import exp, log

import pytest

from factorlab.research.fixed_income import (
    Bond, PaymentCalendar, YieldConvention, Position, DiscountCurve, cashflows, accrued_interest,
    year_fraction, yield_metrics, yield_from_price, curve_price, portfolio_risk, yield_portfolio_risk,
    scenario_pnl, duration_match, curve_from_quotes, bootstrap, benchmark_yield_spread,
)


@pytest.fixture
def calendar():
    start, end = date(2020, 1, 1), date(2040, 12, 31)
    days = tuple(start+timedelta(days=i) for i in range((end-start).days+1))
    return PaymentCalendar('CONTROL_ALL_DATES', start, end, days)


@pytest.fixture
def bond(calendar):
    return Bond('TEST', 'USD', 100, .05, 2, date(2024, 1, 1), date(2029, 1, 1),
                'ACT/ACT ICMA', calendar)


@pytest.fixture
def curve():
    return DiscountCurve('CONTROL', datetime(2024, 1, 1, tzinfo=timezone.utc),
        datetime(2024, 1, 1, tzinfo=timezone.utc), 'CONTROL', 'USD', ('1Y', '3Y', '10Y'),
        'continuous_zero', (0., 1., 3., 10.), (1., exp(-.04), exp(-.12), exp(-.4)), 'CONTROLLED')


@pytest.mark.parametrize('coupon,yield_',[(.05,.05),(.03,.05),(.07,.05),(.05,-.01)])
def test_price_yield_round_trip(bond, coupon, yield_):
    b = replace(bond, coupon=coupon)
    c = YieldConvention(2, '30E/360')
    result = yield_metrics(b, b.issue, yield_, c)
    expected = sum((100*coupon/2+(100 if i == 10 else 0))/(1+yield_/2)**i for i in range(1, 11))
    assert result['dirty_price'] == pytest.approx(expected)
    assert yield_from_price(b, b.issue, result['clean_price'], c) == pytest.approx(yield_, abs=1e-11)
    if yield_ == .05:
        assert (result['dirty_price'] > 100) == (coupon > .05) if coupon != .05 else result['dirty_price'] == pytest.approx(100)


@pytest.mark.parametrize('frequency',[1,2,4,12])
@pytest.mark.parametrize('basis',['ACT/365F','ACT/360','30E/360','ACT/ACT ICMA'])
def test_accrual_and_frequencies(bond, frequency, basis):
    b = replace(bond, frequency=frequency, day_count=basis)
    flows = cashflows(b)
    assert len(flows) == 5*frequency
    assert sum(x.principal for x in flows) == 100
    settlement = date(2024, 1, 16)
    first = flows[0]
    assert accrued_interest(b, settlement) == pytest.approx(5*year_fraction(b.issue, settlement,
        basis, reference=(first.accrual_start,first.accrual_end), frequency=frequency))
    assert accrued_interest(b, b.issue) == 0
    assert accrued_interest(b, b.maturity) == 0
    assert all(f.status == 'SCHEDULED_NOT_OBSERVED' for f in flows)


def test_zero_boundary_and_negative_yield(bond):
    b = replace(bond, coupon=0, frequency=0, kind='zero', day_count='ACT/365F')
    c = YieldConvention(1, 'ACT/365F')
    r = yield_metrics(b, b.issue, -.01, c)
    t = (b.maturity-b.issue).days/365
    assert r['dirty_price'] == pytest.approx(100/.99**t)
    assert r['macaulay_duration'] == pytest.approx(t)
    assert accrued_interest(b, date(2025,1,1)) == 0
    assert yield_metrics(b, b.maturity, .05, c)['modified_duration'] is None
    with pytest.raises(ValueError, match='future cashflows'):
        yield_from_price(b,b.maturity,100,c)
    with pytest.raises(ValueError, match='outside bond life'):
        yield_metrics(b,b.issue-timedelta(days=1),.05,c)


def test_zero_discount_time_yield_is_unidentifiable(bond):
    b=replace(bond,kind='zero',coupon=0,frequency=0,day_count='ACT/365F',
        issue=date(2024,1,30),maturity=date(2024,1,31))
    convention=YieldConvention(2,'30E/360')
    assert yield_metrics(b,b.issue,.05,convention)['dirty_price']==100
    with pytest.raises(ValueError,match='unidentifiable'):
        yield_from_price(b,b.issue,100,convention)


def test_derivatives(bond):
    settlement, y, h = date(2024,3,17), .047, 1e-4
    c = YieldConvention(2, 'ACT/365F')
    r = yield_metrics(bond,settlement,y,c)
    down = yield_metrics(bond,settlement,y-h,c)['dirty_price']
    up = yield_metrics(bond,settlement,y+h,c)['dirty_price']
    p = r['dirty_price']
    assert r['modified_duration'] == pytest.approx((down-up)/(2*h*p),rel=1e-7)
    assert r['convexity'] == pytest.approx((down+up-2*p)/(h*h*p),rel=1e-7)
    assert r['dv01'] == pytest.approx((down-up)/2,rel=1e-7)


def test_failures(bond):
    c = YieldConvention(2,'ACT/365F')
    with pytest.raises(ValueError,match='yield must exceed'):
        yield_metrics(bond,bond.issue,-2,c)
    with pytest.raises(ValueError,match='solve failed'):
        yield_from_price(bond,bond.issue,100,c,bracket=(.5,1))
    with pytest.raises(ValueError,match='solve failed'):
        yield_from_price(bond,bond.issue,97,c,maxiter=1)
    for kwargs in ({'issue':date(2024,2,1)},{'kind':'callable'},{'frequency':3},{'day_count':'ACT/ACT ISDA'}):
        with pytest.raises(ValueError):
            replace(bond,**kwargs)


def test_business_adjustment(calendar,bond):
    days = tuple(d for d in calendar.business_dates if d.weekday()<5)
    cal = replace(calendar, identity='CONTROL_WEEKDAYS_ONLY', business_dates=days)
    assert cal.adjust(date(2024,8,31),'following') == date(2024,9,2)
    assert cal.adjust(date(2024,8,31),'modified_following') == date(2024,8,30)
    assert cal.adjust(date(2024,8,31),'preceding') == date(2024,8,30)
    with pytest.raises(ValueError, match='coverage'):
        cal.adjust(date(2041,1,1),'unadjusted')
    b = replace(bond,calendar=cal,issue=date(2023,7,1),maturity=date(2028,7,1),adjustment='following')
    flows = cashflows(b)
    f = next(f for f in flows if f.accrual_end==date(2024,7,1))
    assert f.payment_date == f.accrual_end
    f = flows[-1]
    assert f.payment_date == date(2028,7,3)
    assert accrued_interest(b,date(2028,7,2)) == pytest.approx(f.coupon)
    assert accrued_interest(b,f.payment_date) == 0
    assert yield_metrics(b,f.payment_date,.05,YieldConvention(2,'ACT/365F'))['dirty_price']==0


def test_curve_and_shocks(curve):
    assert curve.discount(2)==pytest.approx(exp(-.08))
    assert curve.zero_rate(2,compounding='continuous')==pytest.approx(.04)
    assert curve.forward_rate(1,3,compounding='continuous')==pytest.approx(.04)
    assert curve.parallel(.01).discount(2)==pytest.approx(exp(-.10))
    assert curve.parallel(-.1).discount(2)>1
    twist=curve.twist(-.01,.01)
    assert twist.zero_rate(1,compounding='continuous')==pytest.approx(.03)
    assert twist.zero_rate(10,compounding='continuous')==pytest.approx(.05)
    with pytest.raises(ValueError,match='extrapolation'):
        curve.discount(11)
    for kwargs in ({'discounts':(1,0,.9,.8)},{'times':(0,3,1,10)}, {'qualification':'INCOMPLETE'},
                   {'as_of':datetime(2024,1,1)}, {'extrapolation':'flat'}):
        with pytest.raises(ValueError):
            replace(curve,**kwargs)


def test_quote_and_bootstrap(curve):
    meta={key:getattr(curve,key) for key in ('identity','as_of','built_at','source','currency','qualification')}
    c=curve_from_quotes(quotes=[dict(instrument='Z1',time=1,value=.05)],quote_type='zero',
                        compounding='periodic',frequency=2,**meta)
    assert c.discount(1)==pytest.approx(1/1.025**2)
    c=bootstrap(instruments=[dict(identity='D1',kind='deposit',time=1,rate=.05,accrual=1),
        dict(identity='P2',kind='par',time=2,rate=.06,frequency=1)],**meta)
    assert c.discount(1)==pytest.approx(1/1.05)
    assert .06*c.discount(1)+1.06*c.discount(2)==pytest.approx(1)
    with pytest.raises(ValueError,match='missing earlier'):
        bootstrap(instruments=[dict(identity='P2',kind='par',time=2,rate=.06,frequency=1)],**meta)


def test_portfolio_and_matching(bond,curve):
    shorter=replace(bond,identity='SHORT',maturity=date(2026,1,1))
    positions=[Position(bond,2),Position(shorter,3)]
    r=portfolio_risk(positions,bond.issue,curve)
    singles=[portfolio_risk([p],bond.issue,curve) for p in positions]
    assert r['dv01']==pytest.approx(sum(s['dv01'] for s in singles),rel=1e-10)
    assert r['effective_duration']==pytest.approx(sum(s['present_value']*s['effective_duration'] for s in singles)/r['present_value'])
    assert sum(s['dv01'] for s in r['key_rate_dv01'])==pytest.approx(r['dv01'],rel=1e-7)
    assert scenario_pnl(positions,bond.issue,curve,curve.parallel(.01))<0
    assert scenario_pnl(positions,bond.issue,curve,curve.parallel(-.01))>0
    assert scenario_pnl(positions,bond.issue,curve,curve.twist(-.01,.01)) != scenario_pnl(positions,bond.issue,curve,curve.parallel(.01))
    match=duration_match(singles,100,3,0)
    assert match['long_only']
    assert match['local_parallel_convexity_condition']
    yields=yield_portfolio_risk(positions,bond.issue,[.04,.04],YieldConvention(2,'ACT/365F'))
    assert yields['dv01']>0
    with pytest.raises(ValueError,match='single-currency'):
        portfolio_risk([Position(replace(bond,currency='EUR'),1)],bond.issue,curve)
    with pytest.raises(ValueError,match='distinct'):
        duration_match([singles[0],singles[0]],100,3,0)


def test_modified_following_coverage_boundary():
    start,end=date(2024,6,1),date(2024,6,30)
    days=tuple(start+timedelta(days=i) for i in range(30) if (start+timedelta(days=i)).weekday()<5)
    cal=PaymentCalendar('JUNE_WEEKDAYS',start,end,days)
    assert cal.adjust(end,'modified_following')==date(2024,6,28)
    with pytest.raises(ValueError,match='following'):
        cal.adjust(end,'following')


def test_spread(curve):
    kwargs=dict(bond_id='CREDIT',benchmark_bond_id='GOVT',benchmark_curve_id='GOVT_CURVE',maturity=date(2029,1,1),
        benchmark_maturity=date(2029,1,1),as_of=curve.as_of,benchmark_as_of=curve.as_of,
        currency='USD',benchmark_currency='USD',bond_yield=.05,benchmark_yield=.04,
        convention='periodic:2:ACT365F',benchmark_convention='periodic:2:ACT365F')
    assert benchmark_yield_spread(**kwargs)['spread_bps']==pytest.approx(100)
    with pytest.raises(ValueError,match='matched'):
        benchmark_yield_spread(**(kwargs|{'benchmark_currency':'EUR'}))
