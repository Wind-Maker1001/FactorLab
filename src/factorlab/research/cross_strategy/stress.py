"""Synchronized fixed-return stresses; execution mechanisms require native evidence."""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from factorlab.research.monte_carlo.resampling import stationary_indices


@dataclass(frozen=True)
class JointStress:
    scenario_id: str
    kind: str
    magnitude: float = 1.
    strategy: str | None = None


def transform_returns(returns, scenario, *, funding_pnl_returns=None,
                      asset_pnl_returns=None):
    """Apply one declared shock to the complete synchronous historical panel.

    Economic component inputs are NAV-denominated return contributions on the
    exact same interval/strategy axes. Funding reversal replaces f by -f.
    """
    if (returns.empty or not returns.index.is_unique or not returns.index.is_monotonic_increasing
            or not np.isfinite(returns.to_numpy()).all()):
        raise ValueError('complete synchronous history required')
    if not np.isfinite(scenario.magnitude) or scenario.magnitude < 0:
        raise ValueError('finite nonnegative stress magnitude required')
    value = returns.copy()
    kind, size = scenario.kind, scenario.magnitude
    if kind == 'baseline':
        pass
    elif kind == 'volatility':
        value = returns.mean()+(returns-returns.mean())*size
    elif kind == 'correlation':
        if size > 1:
            raise ValueError('correlation mixing must be in [0,1]')
        vol = returns.std(ddof=1)
        if (vol <= 0).any():
            return {'status': 'DEGENERATE_VARIANCE', 'returns': None}
        standardized = (returns-returns.mean())/vol
        common = standardized.mean(axis=1)
        common_vol = common.std(ddof=1)
        if common_vol == 0:
            return {'status': 'DEGENERATE_COMMON_FACTOR', 'returns': None}
        mixed = standardized*(1-size)+np.outer(common/common_vol, np.ones(len(vol)))*size
        mixed_vol = mixed.std(ddof=1)
        if (mixed_vol <= 0).any():
            return {'status': 'DEGENERATE_VARIANCE', 'returns': None}
        value = mixed/mixed_vol*vol+returns.mean()
    elif kind == 'common_loss':
        value.iloc[-1] -= size
    elif kind == 'strategy_loss':
        if scenario.strategy not in returns.columns:
            raise ValueError('strategy shock must identify a declared strategy')
        value.loc[value.index[-1], scenario.strategy] -= size
    elif kind in {'funding_reversal', 'asset_loss'}:
        component = funding_pnl_returns if kind == 'funding_reversal' else asset_pnl_returns
        if component is None:
            return {'status': 'UNSUPPORTED', 'reason': 'actual economic component unavailable', 'returns': None}
        if (not component.index.equals(returns.index) or not component.columns.equals(returns.columns)
                or not np.isfinite(component.to_numpy()).all()):
            raise ValueError('economic component must exactly align with all strategies and dates')
        value = returns-(2*size if kind == 'funding_reversal' else size)*component
    elif kind == 'liquidity_execution':
        return {'status': 'UNSUPPORTED', 'reason': 'native order-level execution replay required', 'returns': None}
    else:
        raise ValueError('unknown stress kind')
    if (value.to_numpy() < -1).any():
        return {'status': 'CAPITAL_EXHAUSTION_SCENARIO', 'returns': None}
    return {'status': 'COMPLETED', 'estimand': 'FIXED_RETURN_STRESS', 'returns': value}


def joint_bootstrap(returns, *, steps, paths, mean_block_length=20., seed=2102):
    """One calendar-index draw per path, shared by every strategy column."""
    if not np.isfinite(returns.to_numpy()).all():
        raise ValueError('missing returns cannot be bootstrap scenarios')
    indices = stationary_indices(len(returns), steps, paths,
        mean_block_length=mean_block_length, seed=seed)
    return returns.to_numpy()[indices], indices
