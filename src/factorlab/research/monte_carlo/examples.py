"""Synthetic equal-weight inputs for standalone Monte Carlo examples."""
import numpy as np
from factorlab.research.monte_carlo import MonteCarloInput


def make_inputs(cell, input_seed=1729):
    n = cell['assets']
    correlation = np.full((n, n), .3)
    np.fill_diagonal(correlation, 1.)
    if cell['model'] == 'gbm':
        return MonteCarloInput(weights=np.full(n, 1/n), drift=np.full(n, .05),
            volatility=np.full(n, .2), correlation=correlation)
    history = np.random.RandomState(input_seed).standard_normal((4096, n))
    history = history @ np.linalg.cholesky(correlation).T
    history = np.expm1((.05-.5*.2**2)/252 + .2/np.sqrt(252)*history)
    timestamps = np.datetime64('2000-01-01') + np.arange(len(history)).astype('timedelta64[D]')
    return MonteCarloInput(weights=np.full(n, 1/n), historical_returns=history,
        timestamps=timestamps, available_at=timestamps, as_of=str(timestamps[-1]))

