"""Offline parameter evaluations extracted from completed accounts, without replay."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from types import MappingProxyType
from typing import Mapping

import numpy as np
import pandas as pd

from factorlab.evaluation.research import EvaluationResult, MetricValue
from factorlab.metrics.risk import downside_rms, sample_beta, sharpe_ratio, sortino_ratio


# Units describe the estimand, not a cross-metric normalization.
METRICS = {
    'net_return': ('fraction/window', 1), 'mean_net_daily_return': ('fraction/day', 1),
    'sharpe': ('annualized ratio', 1),
    'sortino': ('annualized ratio', 1), 'max_drawdown': ('positive loss fraction', -1),
    'cvar95': ('daily loss fraction', -1), 'downside_risk': ('annualized fraction', -1),
    'turnover': ('notional/initial capital/window', -1), 'beta': ('ratio', -1),
    'correlation': ('ratio', -1), 'fees': ('account currency', -1),
    'transaction_cost': ('account currency', -1), 'fills': ('executions', 1),
}


def metric(value, reason='undefined statistic'):
    """Represent undefined statistics explicitly, never as ranking sentinels."""
    return (MetricValue(float(value), 'OK') if value is not None and math.isfinite(value)
            else MetricValue(None, 'NOT_COMPUTABLE', reason))


@dataclass(frozen=True)
class Candidate:
    strategy_id: str
    candidate_id: str
    coordinates: Mapping[str, str | float | int | bool | None]
    purpose: str = 'SEARCH'

    def __post_init__(self):
        if not self.strategy_id or not self.candidate_id or self.purpose not in {'SEARCH', 'DIAGNOSTIC'}:
            raise ValueError('strategy, candidate and SEARCH/DIAGNOSTIC purpose required')
        coords = dict(self.coordinates)
        if not coords or any(not isinstance(k, str) or not k for k in coords):
            raise ValueError('named parameter coordinates required')
        for value in coords.values():
            if value is not None and not isinstance(value, (str, float, int, bool)):
                raise ValueError('coordinates must be JSON scalars; null means inactive')
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError('nonfinite parameter coordinate')
        object.__setattr__(self, 'coordinates', MappingProxyType(coords))


@dataclass(frozen=True)
class SurfaceContext:
    dataset_id: str
    window_id: str
    role: str
    start: str
    end: str
    market_state: str
    cost_definition: str
    benchmark_id: str
    periods_per_year: int = 365
    qualification: str = 'HISTORICAL_REUSE_PSEUDO_OOS'

    def __post_init__(self):
        if self.role not in {'TRAIN', 'VALIDATION', 'TEST', 'HISTORICAL_REUSE'}:
            raise ValueError('invalid research role')
        for name in ('dataset_id', 'window_id', 'market_state', 'cost_definition', 'benchmark_id',
                     'qualification'):
            if not isinstance(getattr(self, name), str) or not getattr(self, name):
                raise ValueError(name + ' required')
        start, end = pd.Timestamp(self.start), pd.Timestamp(self.end)
        if (start.tzinfo is None or end.tzinfo is None or start.utcoffset().total_seconds() != 0
                or end.utcoffset().total_seconds() != 0 or not start < end):
            raise ValueError('ordered nonempty UTC half-open bounds required')
        if isinstance(self.periods_per_year, bool) or not isinstance(self.periods_per_year, int) or self.periods_per_year < 1:
            raise ValueError('positive annualization required')


@dataclass(frozen=True)
class SurfaceRow:
    candidate: Candidate
    context: SurfaceContext
    metrics: Mapping[str, MetricValue]
    source_receipt: str
    status: str = 'COMPLETED'
    reason: str = ''

    def __post_init__(self):
        if self.status not in {'COMPLETED', 'FAILED', 'INFEASIBLE', 'UNFINISHED'}:
            raise ValueError('invalid account status')
        if not self.source_receipt or (self.status != 'COMPLETED' and not self.reason):
            raise ValueError('receipt and unavailable account reason required')
        metrics = dict(self.metrics)
        for name, value in metrics.items():
            if not name or not isinstance(value, MetricValue):
                raise ValueError('named MetricValue entries required')
            if value.status == 'OK':
                if value.value is None or not math.isfinite(value.value):
                    raise ValueError('OK metric must be finite')
            elif value.status != 'NOT_COMPUTABLE' or value.value is not None or not value.reason:
                raise ValueError('undefined metric must carry null and reason')
        object.__setattr__(self, 'metrics', MappingProxyType(metrics))

    def value(self, name):
        if self.status != 'COMPLETED':
            return MetricValue(None, 'NOT_COMPUTABLE', self.reason)
        return self.metrics.get(name, MetricValue(None, 'NOT_COMPUTABLE', 'missing ' + name + ' receipt'))

    def to_dict(self):
        from dataclasses import asdict
        return dict(candidate=dict(strategy_id=self.candidate.strategy_id,
                    candidate_id=self.candidate.candidate_id, coordinates=dict(self.candidate.coordinates),
                    purpose=self.candidate.purpose), context=asdict(self.context),
                    metrics={k: asdict(v) for k, v in self.metrics.items()},
                    source_receipt=self.source_receipt, status=self.status, reason=self.reason)


def homogeneous(rows):
    """Reject cross-window, cross-strategy and duplicate-candidate selection panels."""
    rows = tuple(rows)
    if not rows:
        raise ValueError('nonempty evaluation panel required')
    first = rows[0]
    if any(r.context != first.context or r.candidate.strategy_id != first.candidate.strategy_id for r in rows):
        raise ValueError('one strategy and complete evaluation context per panel required')
    ids = [r.candidate.candidate_id for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError('duplicate candidate evaluations')
    return rows


def account_row(candidate, context, daily, fills, *, capital, source_receipt,
                benchmark=None, fees=None, transaction_cost=None):
    """Extract metrics from a net daily account and actual fill ledger.

    ``daily`` has equity and return; index is the complete UTC daily calendar.
    Fill notionals and supplied cost totals are in account currency. Benchmark
    returns must match this calendar exactly; missing inputs remain unavailable.
    CVaR95 is the fractional empirical upper 5% tail of daily losses. Sortino
    uses zero MAR and the all-observation root-mean-square negative return.
    """
    if not math.isfinite(capital) or capital <= 0:
        raise ValueError('positive initial capital required')
    expected = pd.date_range(context.start, context.end, inclusive='left', freq='D')
    if not daily.index.equals(expected):
        raise ValueError('complete declared UTC daily calendar required')
    values = daily['return'].to_numpy(float)
    equity = daily.equity.to_numpy(float)
    if (not np.isfinite(values).all() or (values < -1).any() or not np.isfinite(equity).all()
            or (equity < 0).any() or not np.allclose(capital * np.cumprod(1 + values), equity, rtol=1e-8, atol=1e-8)):
        raise ValueError('finite net returns must reconcile to account equity')
    n = len(values)
    std = np.std(values, ddof=1) if n > 1 else 0.
    downside = downside_rms(values)
    losses = np.sort(-values)[::-1]
    tail = .05 * n
    whole = int(tail)
    cvar = (losses[:whole].sum() + (tail - whole) * losses[whole]) / tail
    peaks = np.maximum.accumulate(np.r_[capital, equity])[1:]
    ann = np.sqrt(context.periods_per_year)
    metrics = dict(net_return=metric(equity[-1] / capital - 1), mean_net_daily_return=metric(values.mean()),
        sharpe=metric(sharpe_ratio(values, periods_per_year=context.periods_per_year), 'zero variance or fewer than two days'),
        sortino=metric(sortino_ratio(values, periods_per_year=context.periods_per_year), 'zero downside deviation'),
        downside_risk=metric(downside * ann), max_drawdown=metric(np.max(1 - equity / peaks)),
        cvar95=metric(cvar), fees=metric(fees, 'missing fee receipt'),
        transaction_cost=metric(transaction_cost, 'missing total cost receipt'))
    if fills is None:
        metrics.update(fills=metric(None, 'missing fill ledger'), turnover=metric(None, 'missing fill ledger'))
    else:
        notionals = fills.notional.to_numpy(float)
        if not np.isfinite(notionals).all():
            raise ValueError('finite actual fill notionals required')
        metrics.update(fills=metric(len(fills)), turnover=metric(np.abs(notionals).sum() / capital))
    if benchmark is None:
        metrics.update(beta=metric(None, 'missing benchmark'), correlation=metric(None, 'missing benchmark'))
    else:
        if not benchmark.index.equals(daily.index) or not np.isfinite(benchmark.to_numpy(float)).all():
            raise ValueError('benchmark must have the same complete calendar')
        b = benchmark.to_numpy(float)
        bvar = np.var(b, ddof=1) if n > 1 else 0.
        cov = np.cov(values, b, ddof=1)[0, 1] if n > 1 else 0.
        metrics.update(beta=metric(sample_beta(values, b, bvar) if bvar else None, 'zero benchmark variance'),
                       correlation=metric(cov / (std * np.sqrt(bvar)) if std and bvar else None,
                                          'zero strategy or benchmark variance'))
    return SurfaceRow(candidate, context, metrics, source_receipt)


def evaluation_row(candidate, context, result: EvaluationResult, *, source_receipt):
    """Adapt existing typed evaluation metrics without rerunning any account.

    Additional estimands absent from EvaluationResult remain unavailable. Caller
    binds research role separately: EvaluationContext.stage is not a split role.
    """
    if result.context.dataset_id != context.dataset_id or result.context.benchmark_id != context.benchmark_id:
        raise ValueError('evaluation identities differ from surface context')
    calendar = tuple(t.strftime('%Y-%m-%d') for t in pd.date_range(context.start, context.end, inclusive='left', freq='D'))
    if result.context.calendar != calendar or result.context.periods_per_year != context.periods_per_year:
        raise ValueError('evaluation calendar or annualization differs')
    aliases = dict(net_return='cumulative_return', sharpe='sharpe_ratio', sortino='sortino_ratio',
                   max_drawdown='maximum_drawdown', turnover='portfolio_turnover',
                   transaction_cost='total_transaction_cost', fills='number_of_trades')
    metrics = {name: result.metrics.get(aliases.get(name, name),
               metric(None, 'not supplied by evaluation: ' + name)) for name in METRICS}
    return SurfaceRow(candidate, context, metrics, source_receipt)


def surface_json(rows):
    """Strict portable machine-readable surface; no account or chart dependency."""
    return json.dumps({'schema_version': 1, 'metric_definitions': METRICS,
                       'rows': [r.to_dict() for r in rows]}, sort_keys=True, indent=2, allow_nan=False)


def load_surface(text):
    data = json.loads(text)
    if data['schema_version'] != 1:
        raise ValueError('unsupported parameter surface version')
    return tuple(SurfaceRow(Candidate(**r['candidate']), SurfaceContext(**r['context']),
                  {k: MetricValue(**v) for k, v in r['metrics'].items()}, r['source_receipt'],
                  r['status'], r['reason']) for r in data['rows'])
