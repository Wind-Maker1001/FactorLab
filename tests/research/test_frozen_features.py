"""Causal tensor-feature reuse and isolation across research scopes."""
import numpy as np
import pandas as pd
import pytest

from factorlab.research.frozen_features import FrozenFeatureSession
from tests.research.causal_invariants import assert_history_equal, future_variants


def panel():
    index = pd.bdate_range('2014-01-02', periods=280)
    random = np.random.default_rng(17)
    close = pd.DataFrame(100 * np.exp(np.cumsum(random.normal(0, .01, (280, 3)), axis=0)),
                         index=index, columns=['a', 'b', 'c'])
    close.loc[index[:18], 'c'] = np.nan
    close.loc[index[75:79], 'b'] = np.nan
    benchmark = close.a * .6 + close.b * .4
    return close, benchmark


def kernel(window):
    def compute(market, benchmark, names):
        close = market.close.loc[:, names]
        returns = close.pct_change(fill_method=None)
        zero = returns.fillna(0)
        return dict(mean=close.rolling(window).mean(),
                    benchmark=benchmark.gt(benchmark.rolling(200).mean()),
                    cov=np.stack([zero.rolling(window).cov(zero[name]).fillna(0).to_numpy()
                                  for name in names], axis=2))
    return compute


@pytest.mark.parametrize('names', [('a', 'b', 'c'), ('c', 'a')])
def test_batch_matches_every_causal_prefix_and_future_perturbation(names):
    close, benchmark = panel()
    compute = kernel(42)
    scope = FrozenFeatureSession(close, benchmark, {'cov42': compute})
    for position in (0, 17, 41, 42, 78, 131, 199, 251, 279):
        cutoff = close.index[position]
        expected = compute(type('Market', (), {'close': close.iloc[:position + 1]})(),
                           benchmark.iloc[:position + 1], list(names))
        observed = scope.get('cov42', names, cutoff)
        assert_history_equal(expected, observed, cutoff, times=close.index, rtol=0, atol=1e-12)
    cutoff = close.index[199]
    expected = scope.get('cov42', names, cutoff)
    for _, changed in future_variants(close, cutoff):
        changed_benchmark = benchmark.reindex(changed.index)
        altered = FrozenFeatureSession(changed, changed_benchmark, {'cov42': compute})
        assert_history_equal(expected, altered.get('cov42', names, cutoff), cutoff,
                             times=close.index, rtol=0, atol=1e-12)
    assert scope.stats == {'computations': 1, 'memory_hits': 9}


def test_owned_revision_order_parameters_and_mutating_consumer():
    close, benchmark = panel()
    original = close.copy()
    scope = FrozenFeatureSession(close, benchmark, {'short': kernel(10), 'long': kernel(42)})
    cutoff = close.index[-1]
    first = scope.get('short', ['b', 'a'], cutoff)
    first['mean'].iloc[-1] = -10
    with pytest.raises(ValueError):
        first['cov'][-1] = 1
    close.iloc[-1] *= 2
    benchmark.iloc[-1] *= 2
    again = scope.get('short', ['b', 'a'], cutoff)
    assert list(again['mean'].columns) == ['b', 'a']
    assert (again['mean'].iloc[-1] > 0).all()
    assert not scope.get('long', ['b', 'a'], cutoff)['mean'].equals(again['mean'])
    assert list(scope.get('short', ['a', 'b'], cutoff)['mean'].columns) == ['a', 'b']
    revised = FrozenFeatureSession(close, benchmark, {'short': kernel(10)})
    assert not revised.get('short', ['b', 'a'], cutoff)['mean'].equals(again['mean'])
    assert scope.stats == {'computations': 3, 'memory_hits': 1}
    assert scope.retained_bytes > original.memory_usage().sum()


def test_calendar_binding_rejects_misaligned_benchmark():
    close, benchmark = panel()
    with pytest.raises(ValueError, match='calendars differ'):
        FrozenFeatureSession(close, benchmark.iloc[1:], {'rolling': kernel(42)})
