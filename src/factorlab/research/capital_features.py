"""Bind frozen market kernels to a process-local research feature session."""
from contextlib import contextmanager

from .frozen_features import FrozenFeatureSession


@contextmanager
def capital_feature_entry(close, benchmark, entry, rules, iterations):
    """Yield an entry callable and feature scope; never cache financial state."""
    rolling, iteration = rules.rolling_features, iterations.features

    def rolling_kernel(market, benchmark, names):
        rules.FEATURES.clear()
        return rolling(market, benchmark, names)

    def iteration_kernel(market, benchmark, names):
        iterations.CACHE.clear()
        return iteration(market, benchmark, names)

    scope = FrozenFeatureSession(close, benchmark,
        {'return_rules': rolling_kernel, 'iterate_400': iteration_kernel})

    def adapted(*args, **kwargs):
        rules.rolling_features = lambda market, benchmark, names: scope.get(
            'return_rules', names, benchmark.index[-1])
        iterations.features = lambda market, benchmark, names: scope.get(
            'iterate_400', names, benchmark.index[-1])
        try:
            return entry(*args, **kwargs)
        finally:
            rules.rolling_features = rolling
            iterations.features = iteration

    try:
        yield adapted, scope
    finally:
        rules.rolling_features = rolling
        iterations.features = iteration
