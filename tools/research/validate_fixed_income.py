"""Independent closed-form, finite-difference and isolated QuantLib comparisons."""
import argparse
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import importlib.metadata as metadata
import json
from math import exp
from pathlib import Path
import sys
from time import perf_counter


def validate():
    import QuantLib as ql
    import psutil
    from factorlab.research.fixed_income import (
        Bond, PaymentCalendar, YieldConvention, accrued_interest, cashflows, yield_metrics,
        yield_from_price, DiscountCurve, curve_price,
    )
    started = perf_counter()
    start, end = date(2020,1,1), date(2040,12,31)
    cal = PaymentCalendar('CONTROL_ALL_DATES', start, end,
        tuple(start+timedelta(days=i) for i in range((end-start).days+1)))
    issue, maturity, settlement = date(2024,1,1), date(2029,1,1), date(2024,3,17)
    def qdate(d):
        return ql.Date(d.day,d.month,d.year)
    schedule = ql.Schedule(qdate(issue),qdate(maturity),ql.Period(ql.Semiannual),ql.NullCalendar(),
                           ql.Unadjusted,ql.Unadjusted,ql.DateGeneration.Backward,False)
    basis = ql.ActualActual(ql.ActualActual.ISMA)
    bond = Bond('CONTROL','USD',100,.05,2,issue,maturity,'ACT/ACT ICMA',cal)
    qb = ql.FixedRateBond(0,100,schedule,[.05],basis)
    convention = YieldConvention(2,'ACT/365F')
    errors = []
    rows = []
    def record(name,actual,expected,tolerance):
        error = abs(actual-expected)
        rows.append(dict(name=name,actual=actual,expected=expected,absolute_error=error,tolerance=tolerance))
        if error>tolerance:
            errors.append(name)
    for y in (-.01,.03,.05,.07):
        rate = ql.InterestRate(y,ql.Actual365Fixed(),ql.Compounded,ql.Semiannual)
        result = yield_metrics(bond,settlement,y,convention)
        pv = ql.CashFlows.npv(qb.cashflows(),rate,False,qdate(settlement),qdate(settlement))
        record(f'QuantLib_dirty_{y}',result['dirty_price'],pv,1e-9)
        record(f'QuantLib_accrued_{y}',result['accrued_interest'],qb.accruedAmount(qdate(settlement)),1e-10)
        record(f'QuantLib_duration_{y}',result['modified_duration'],
            ql.CashFlows.duration(qb.cashflows(),y,ql.Actual365Fixed(),ql.Compounded,ql.Semiannual,
                                 ql.Duration.Modified,False,qdate(settlement),qdate(settlement)),1e-9)
        record(f'QuantLib_convexity_{y}',result['convexity'],
            ql.CashFlows.convexity(qb.cashflows(),rate,False,qdate(settlement),qdate(settlement)),1e-8)
        record(f'YTM_roundtrip_{y}',yield_from_price(bond,settlement,result['clean_price'],convention),y,1e-11)
        h=1e-4
        low=yield_metrics(bond,settlement,y-h,convention)['dirty_price']
        high=yield_metrics(bond,settlement,y+h,convention)['dirty_price']
        record(f'FD_duration_{y}',result['modified_duration'],(low-high)/(2*h*result['dirty_price']),1e-6)
        record(f'FD_convexity_{y}',result['convexity'],(low+high-2*result['dirty_price'])/(h*h*result['dirty_price']),1e-5)
    counters={'ACT/365F':ql.Actual365Fixed(),'ACT/360':ql.Actual360(),
              '30E/360':ql.Thirty360(ql.Thirty360.European),'ACT/ACT ICMA':basis}
    for frequency in (1,2,4,12):
        schedule=ql.Schedule(qdate(issue),qdate(maturity),ql.Period(12//frequency,ql.Months),
            ql.NullCalendar(),ql.Unadjusted,ql.Unadjusted,ql.DateGeneration.Backward,False)
        for name,counter in counters.items():
            b=replace(bond,frequency=frequency,day_count=name)
            reference=ql.FixedRateBond(0,100,schedule,[.05],counter)
            record(f'QuantLib_coupon_total_{frequency}_{name}',sum(f.coupon for f in cashflows(b)),
                sum(f.amount() for f in reference.cashflows())-100,1e-9)
            record(f'QuantLib_accrual_{frequency}_{name}',accrued_interest(b,settlement),
                reference.accruedAmount(qdate(settlement)),1e-9)
    record('closed_form_par',yield_metrics(bond,issue,.05,YieldConvention(2,'30E/360'))['dirty_price'],100,1e-10)
    z=replace(bond,kind='zero',coupon=0,frequency=0,day_count='ACT/365F')
    t=(maturity-issue).days/365
    record('closed_form_zero',yield_metrics(z,issue,.03,convention)['dirty_price'],100/1.015**(2*t),1e-10)
    curve=DiscountCurve('CONTROL',datetime(2024,1,1,tzinfo=timezone.utc),
        datetime(2024,1,1,tzinfo=timezone.utc),'CONTROL','USD',('1Y','10Y'),'continuous',
        (0,1,10),(1,exp(-.04),exp(-.4)),'CONTROLLED')
    dates=[qdate(issue),qdate(date(2025,1,1)),qdate(date(2034,1,1))]
    # Non-leap annual tenor labels are mapped to actual ACT/365F node times.
    qcurve=ql.DiscountCurve(dates,[1,exp(-.04*((date(2025,1,1)-issue).days/365)),
                                     exp(-.04*((date(2034,1,1)-issue).days/365))],ql.Actual365Fixed())
    for t in (.5,2,5):
        record('QuantLib_curve_'+str(t),curve.discount(t),qcurve.discount(t),1e-12)
    actual=curve_price(bond,settlement,curve)['present_value']
    expected=sum(f.amount*exp(-.04*(f.payment_date-settlement).days/365)
                 for f in cashflows(bond) if f.payment_date>settlement)
    record('independent_conditional_curve_PV',actual,expected,1e-10)
    mem=psutil.Process().memory_info()
    return dict(schema_version=1,qualification='CONTROLLED_NOT_MARKET_EVIDENCE',
        python=sys.version,executable=sys.executable,
        versions={x:metadata.version(x) for x in ['QuantLib','scipy','numpy','psutil']},
        wall_seconds=perf_counter()-started,peak_working_set_bytes=getattr(mem,'peak_wset',None),
        resident_bytes=mem.rss,comparisons=rows,failures=errors)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    result=validate()
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='comparisons'},indent=2))
    if result['failures']:
        raise SystemExit(1)


if __name__=='__main__':
    main()
