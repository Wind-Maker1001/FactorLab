"""Frozen, causal capital allocation of already-net strategy returns."""
from dataclasses import asdict, dataclass
import hashlib
import json
from math import sqrt

import numpy as np
import pandas as pd

from factorlab.portfolio.optimizer import OptimizationInput, OptimizerConfig, PortfolioOptimizer
from factorlab.portfolio._contracts import OptimizationError
from factorlab.metrics.robustness import holm_adjust
from factorlab.research.monte_carlo.resampling import stationary_indices
from factorlab.research.real_model_study import hac_mean_se


@dataclass(frozen=True)
class AllocationProtocol:
    methods: tuple[str, ...] = ('equal', 'minimum_variance', 'risk_parity', 'hrp', 'cvar')
    lookback: int = 126
    rebalance_every: int = 21
    initial_capital: float = 10000.
    investment: float = .95
    max_weight: float = 1.
    transfer_cost_bps: float = 5.
    periods_per_year: int = 252
    return_period: str = 'daily'
    bootstrap_paths: int = 999
    mean_block_length: float = 20.
    seed: int = 2102
    risk_budget: tuple[float, ...] = ()
    cvar_beta: float = .95
    qualification: str = 'HISTORICAL_REUSE_PSEUDO_OOS'

    def __post_init__(self):
        allowed = {'equal', 'minimum_variance', 'risk_budgeting', 'risk_parity', 'hrp', 'cvar'}
        if (not self.methods or len(set(self.methods)) != len(self.methods)
                or 'equal' not in self.methods or set(self.methods)-allowed):
            raise ValueError('unique frozen methods including equal required')
        for name in ('lookback', 'rebalance_every', 'periods_per_year', 'bootstrap_paths'):
            if type(getattr(self, name)) is not int or getattr(self, name) < 2:
                raise ValueError(name+' must be an integer >= 2')
        if (not np.isfinite([self.initial_capital, self.investment, self.max_weight,
                             self.transfer_cost_bps, self.mean_block_length]).all()
                or self.initial_capital <= 0 or not 0 < self.investment <= 1
                or not 0 < self.max_weight <= 1 or not 0 <= self.transfer_cost_bps < 10000
                or self.mean_block_length < 1 or not 0 < self.cvar_beta < 1):
            raise ValueError('invalid capital, cost, budget or inference protocol')
        if type(self.seed) is not int or not 0 <= self.seed < 2**32:
            raise ValueError('invalid seed')


def protocol_identity(protocol):
    return hashlib.sha256(json.dumps(asdict(protocol), sort_keys=True).encode()).hexdigest()


def limited_result(protocol, reason):
    """Retain the declared comparison family when source evidence is unavailable."""
    outcomes = {method: {'status': 'DATA_LIMITED', 'failure': reason,
                         'daily': [], 'decisions': []} for method in protocol.methods}
    return {'estimand': 'FIXED_RETURN_REPLAY', 'qualification': protocol.qualification,
            'protocol': asdict(protocol), 'protocol_identity': protocol_identity(protocol),
            'return_period': protocol.return_period,
            'legacy_aliases': {'daily': 'observation-period records',
                               'mean_daily_net_difference': 'mean_observation_net_difference'},
            'methods': outcomes, 'inference': compare_allocations(outcomes, protocol)}


def replay_allocations(returns, available_at, protocol=AllocationProtocol()):
    """Transfer costs are incremental; strategy trading costs remain embedded.

    A decision at a row's timestamp consumes strictly earlier available rows.
    The resulting capital allocation earns that row's subsequent return interval.
    Input timestamps therefore identify interval starts, not end-of-day marks.
    """
    if (not isinstance(returns, pd.DataFrame) or returns.empty
            or not returns.index.is_unique or not returns.index.is_monotonic_increasing
            or not returns.columns.is_unique or np.isinf(returns.to_numpy()).any()
            or (returns.to_numpy() < -1).any()):
        raise ValueError('ordered net returns >= -1 without infinities required')
    if returns.isna().any().any():
        return limited_result(protocol, {'status': 'MISSING_RETURNS',
            'strategies': returns.columns[returns.isna().any()].tolist()})
    available_at = pd.Series(pd.to_datetime(available_at, utc=True), index=returns.index)
    index = pd.to_datetime(returns.index, utc=True)
    if available_at.isna().any():
        raise ValueError('complete availability timestamps required')
    names = tuple(returns.columns)
    if protocol.risk_budget and len(protocol.risk_budget) != len(names):
        raise ValueError('risk budgets must match strategy labels')
    outcomes = {}
    for method in protocol.methods:
        capital = np.zeros(len(names)); cash = protocol.initial_capital
        records, decisions = [], []
        last_rebalance = None
        failure = None
        for position, decision in enumerate(index):
            eligible = np.flatnonzero((index < decision) & (available_at < decision).to_numpy())
            if len(eligible) < protocol.lookback:
                continue
            before = cash + capital.sum()
            if before <= 0:
                failure = {'status': 'CAPITAL_EXHAUSTED', 'at': str(decision)}
                break
            cost = 0.
            if last_rebalance is None or position-last_rebalance >= protocol.rebalance_every:
                history = returns.iloc[eligible[-protocol.lookback:]].copy()
                history.index = index[eligible[-protocol.lookback:]]
                config = OptimizerConfig(objective=method, investment=protocol.investment,
                    max_weight=protocol.max_weight, return_period=protocol.return_period,
                    **({'risk_budget': dict(zip(names, protocol.risk_budget))} if method == 'risk_budgeting' else {}),
                    **({'cvar_beta': protocol.cvar_beta} if method == 'cvar' else {}))
                try:
                    solved = PortfolioOptimizer(config).optimize(OptimizationInput(
                        symbols=names, decision_time=decision, returns=history,
                        previous_weights=pd.Series(capital/before, index=names)))
                except (OptimizationError, ImportError) as error:
                    failure = {'status': getattr(error, 'status', 'METHOD_UNAVAILABLE'),
                               'message': str(error), 'at': str(decision)}
                    break
                weights = solved.target_weights.reindex(names).to_numpy()
                # Solve cost-funded capital transfer: post-cost NAV * weights.
                rate = protocol.transfer_cost_bps/10000
                lo, hi = 0., before
                for _ in range(64):
                    nav = (lo+hi)/2
                    if nav + rate*np.abs(nav*weights-capital).sum() > before:
                        hi = nav
                    else:
                        lo = nav
                nav = (lo+hi)/2
                cost = rate*np.abs(nav*weights-capital).sum()
                turnover = float(np.abs(nav*weights-capital).sum()/before)
                capital = nav*weights
                cash = nav*(1-protocol.investment)
                decisions.append({'at': str(decision), 'weights': dict(zip(names, weights.tolist())),
                    'turnover': turnover, 'cost': float(cost), 'constraint_checks': dict(solved.constraint_checks),
                    'risk_budget_deviation': _budget_deviation(history, weights, protocol.risk_budget),
                    'input_identity': solved.input_identity})
                last_rebalance = position
            capital *= 1+returns.iloc[position].to_numpy()
            after = float(cash+capital.sum())
            records.append({'at': str(decision), 'net_return': after/before-1,
                            'equity': after, 'cash': float(cash), 'cost': float(cost),
                            'capital_employed': float(capital.sum())})
        outcomes[method] = {'status': 'COMPLETED' if failure is None and records else 'DATA_LIMITED',
                            'failure': failure, 'daily': records, 'decisions': decisions}
    return {'estimand': 'FIXED_RETURN_REPLAY', 'qualification': protocol.qualification,
            'protocol': asdict(protocol), 'protocol_identity': protocol_identity(protocol),
            'return_period': protocol.return_period,
            'legacy_aliases': {'daily': 'observation-period records',
                               'mean_daily_net_difference': 'mean_observation_net_difference'},
            'methods': outcomes, 'inference': compare_allocations(outcomes, protocol)}


def _budget_deviation(history, weights, budget):
    cov = history.cov().to_numpy()
    components = weights*(cov@weights)
    variance = components.sum()
    if variance <= 0:
        return None
    target = np.asarray(budget) if budget else np.full(len(weights), 1/len(weights))
    return float(np.abs(components/variance-target).sum())


def compare_allocations(outcomes, protocol):
    """One-sided centered paired bootstrap; declared failed arms retain family size."""
    baseline = outcomes['equal']
    family = [method for method in protocol.methods if method != 'equal']
    results, pvalues = {}, []
    for method in family:
        arm = outcomes[method]
        if baseline['status'] != 'COMPLETED' or arm['status'] != 'COMPLETED':
            results[method] = {'status': 'UNAVAILABLE'}; pvalues.append(np.nan); continue
        left = pd.DataFrame(baseline['daily']).set_index('at').net_return
        right = pd.DataFrame(arm['daily']).set_index('at').net_return
        if not left.index.equals(right.index) or len(left) < 3:
            results[method] = {'status': 'UNALIGNED_OR_INSUFFICIENT'}; pvalues.append(np.nan); continue
        values = np.column_stack([left, right])
        scale = sqrt(protocol.periods_per_year)
        delta = float((values[:, 1].std(ddof=1)-values[:, 0].std(ddof=1))*scale)
        draws = stationary_indices(len(values), len(values), protocol.bootstrap_paths,
            mean_block_length=protocol.mean_block_length, seed=protocol.seed)
        sampled = values[draws]
        differences = (sampled[:, :, 1].std(axis=0, ddof=1)-sampled[:, :, 0].std(axis=0, ddof=1))*scale
        degenerate = bool(np.ptp(differences) == 0)
        p = np.nan if degenerate else float((1+np.count_nonzero(differences-delta <= delta))/(len(differences)+1))
        net = values[:, 1]-values[:, 0]
        net_bootstrap = sampled[:, :, 1].mean(axis=0)-sampled[:, :, 0].mean(axis=0)
        results[method] = {'status': 'DEGENERATE_VARIANCE' if degenerate else 'ESTIMATED',
            'observations': len(values), 'annualized_volatility_difference': delta,
            'volatility_difference_interval95': np.quantile(differences, [.025, .975]).tolist(),
            'risk_reduction_p': None if degenerate else p,
            'mean_observation_net_difference': float(net.mean()),
            'mean_daily_net_difference': float(net.mean()), 'hac_se': hac_mean_se(net),
            'mean_net_difference_interval95': np.quantile(net_bootstrap, [.025, .975]).tolist()}
        pvalues.append(p)
    adjusted = holm_adjust(pvalues, family_size=len(family)) if family else []
    for method, p in zip(family, adjusted):
        results[method]['holm_p'] = float(p) if np.isfinite(p) else None
    return {'primary': 'annualized_volatility_reduction_vs_equal',
            'alternative': 'method_minus_equal_less_than_zero', 'family': family, 'comparisons': results}
