"""Single-currency bullet-bond risk; no implicit FX or default-probability model."""
from collections import defaultdict
from dataclasses import dataclass
from math import fsum

from .contracts import Bond, cashflows, number
from .valuation import curve_price, yield_metrics


@dataclass(frozen=True)
class Position:
    bond: Bond
    quantity: float

    def __post_init__(self):
        number(self.quantity, 'quantity', positive=True)


def portfolio_risk(positions, settlement, curve, *, bump=1e-4):
    """Curve duration/convexity by central zero-curve shifts, not YTM duration."""
    number(bump, 'bump', positive=True)
    if not positions or {p.bond.currency for p in positions} != {curve.currency}:
        raise ValueError('nonempty single-currency positions matching curve required')
    ids = [p.bond.identity for p in positions]
    if len(set(ids)) != len(ids):
        raise ValueError('aggregate repeated bond identities into one position')
    def value(c):
        return fsum(p.quantity*curve_price(p.bond, settlement, c)['present_value'] for p in positions)
    base = value(curve)
    if base <= 0:
        raise ValueError('risk requires positive remaining portfolio PV')
    down, up = value(curve.parallel(-bump)), value(curve.parallel(bump))
    duration = (down-up)/(2*bump*base)
    convexity = (down+up-2*base)/(base*bump*bump)
    key_dv01 = []
    for i in range(len(curve.times)-1):
        shifts = [0.0]*(len(curve.times)-1)
        shifts[i] = bump
        high = value(curve.shock(shifts, identity=curve.identity+':key_up'))
        shifts[i] = -bump
        low = value(curve.shock(shifts, identity=curve.identity+':key_down'))
        key_dv01.append(dict(time=curve.times[i+1], dv01=(low-high)/(2*bump)*1e-4))
    flows = defaultdict(float)
    for p in positions:
        for flow in cashflows(p.bond):
            if flow.payment_date > settlement:
                flows[flow.payment_date.isoformat()] += p.quantity*flow.amount
    return dict(currency=curve.currency, present_value=base, effective_duration=duration,
        effective_convexity=convexity, dv01=(down-up)/(2*bump)*1e-4,
        key_rate_dv01=key_dv01, cashflows=dict(sorted(flows.items())),
        cashflow_status='SCHEDULED_NOT_OBSERVED', risk_basis='continuous_zero_curve', bump=bump)


def yield_portfolio_risk(positions, settlement, yields, convention):
    """Market-value weighted yield duration and convexity; money DV01 summed."""
    if not positions or len({p.bond.currency for p in positions}) != 1 or len(yields) != len(positions):
        raise ValueError('single currency, one explicit yield per position required')
    metrics = [yield_metrics(p.bond, settlement, y, convention) for p, y in zip(positions, yields)]
    values = [p.quantity*p.bond.face*r['dirty_price']/100 for p, r in zip(positions, metrics)]
    total = fsum(values)
    if total <= 0 or any(v == 0 for v in values):
        raise ValueError('yield portfolio risk requires live positive-value positions')
    return dict(currency=positions[0].bond.currency, present_value=total,
        modified_duration=fsum(v*r['modified_duration'] for v, r in zip(values, metrics))/total,
        macaulay_duration=fsum(v*r['macaulay_duration'] for v, r in zip(values, metrics))/total,
        convexity=fsum(v*r['convexity'] for v, r in zip(values, metrics))/total,
        dv01=fsum(p.quantity*r['dv01'] for p, r in zip(positions, metrics)), risk_basis='individual_ytm')


def scenario_pnl(positions, settlement, base_curve, scenario_curve):
    if (base_curve.currency, base_curve.as_of) != (scenario_curve.currency, scenario_curve.as_of):
        raise ValueError('scenario must preserve curve currency and valuation time')
    if not positions or any(p.bond.currency != base_curve.currency for p in positions):
        raise ValueError('single-currency positions matching scenario required')
    return fsum(p.quantity*(curve_price(p.bond, settlement, scenario_curve)['present_value']
                           - curve_price(p.bond, settlement, base_curve)['present_value']) for p in positions)


def duration_match(asset_risks, liability_pv, liability_duration, liability_convexity):
    """Two-asset PV/duration match; local parallel-shift convexity condition only."""
    import numpy as np
    if len(asset_risks) != 2 or len({r['currency'] for r in asset_risks}) != 1:
        raise ValueError('two same-currency per-unit asset risks required')
    number(liability_pv, 'liability PV', positive=True)
    number(liability_duration, 'liability duration')
    number(liability_convexity, 'liability convexity')
    pv = [number(r['present_value'], 'asset PV', positive=True) for r in asset_risks]
    d = [number(r['effective_duration'], 'asset duration') for r in asset_risks]
    c = [number(r['effective_convexity'], 'asset convexity') for r in asset_risks]
    if abs(d[0]-d[1]) < 1e-10:
        raise ValueError('distinct asset durations required')
    quantities = np.linalg.solve([[pv[0], pv[1]], [pv[0]*d[0], pv[1]*d[1]]],
                                [liability_pv, liability_pv*liability_duration])
    convexity = sum(q*v*x for q, v, x in zip(quantities, pv, c))/liability_pv
    return dict(currency=asset_risks[0]['currency'], quantities=quantities.tolist(),
        long_only=bool((quantities >= 0).all()), asset_convexity=convexity,
        local_parallel_convexity_condition=bool(convexity >= liability_convexity),
        interpretation='LOCAL_PARALLEL_MATCH_NOT_GENERAL_IMMUNITY')


def benchmark_yield_spread(*, bond_id, benchmark_bond_id, benchmark_curve_id, maturity, benchmark_maturity,
                           as_of, benchmark_as_of, currency, benchmark_currency,
                           bond_yield, benchmark_yield, convention, benchmark_convention):
    """Matched-maturity yield spread, not a credit-only attribution or default probability."""
    if not bond_id or not benchmark_bond_id or not benchmark_curve_id or (maturity, as_of, currency, convention) != (
            benchmark_maturity, benchmark_as_of, benchmark_currency, benchmark_convention):
        raise ValueError('explicit identities and matched maturity/time/currency/convention required')
    if as_of.utcoffset() is None:
        raise ValueError('timezone-aware spread observation required')
    return dict(bond_id=bond_id, benchmark_bond_id=benchmark_bond_id, benchmark_curve_id=benchmark_curve_id,
        maturity=maturity.isoformat(), as_of=as_of.isoformat(), currency=currency,
        spread_bps=(number(bond_yield, 'bond yield')-number(benchmark_yield, 'benchmark yield'))*1e4,
        interpretation='MATCHED_YIELD_SPREAD_NOT_DEFAULT_PROBABILITY')
