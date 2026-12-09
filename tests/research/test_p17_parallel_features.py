"""Research task isolation and frozen feature binding boundaries."""
from types import SimpleNamespace

import pandas as pd
import pytest

from factorlab.research.capital_features import capital_feature_entry




def test_feature_adapter_reuses_only_market_and_restores_on_failure():
    index = pd.date_range('2020-01-01', periods=4)
    close = pd.DataFrame({'A': [1., 2., 3., 4.]}, index=index)
    benchmark = close.A
    calls = []

    def kernel(market, benchmark, names):
        calls.append(tuple(names))
        return {'close': market.close[names]}

    rules = SimpleNamespace(rolling_features=kernel, FEATURES={})
    iterations = SimpleNamespace(features=kernel, CACHE={})

    def entry(account, *, fail=False):
        result = rules.rolling_features(None, benchmark.iloc[:2], ['A'])
        if fail:
            raise ValueError('constructor failed')
        return account, result['close']

    with capital_feature_entry(close, benchmark, entry, rules, iterations) as (adapted, scope):
        first, frame = adapted({'cash': 100})
        second, _ = adapted({'cash': 200})
        assert first != second
        assert len(frame) == 2
        assert len(calls) == 1
        assert scope.stats['memory_hits'] == 1
        assert rules.rolling_features is kernel
        with pytest.raises(ValueError, match='constructor failed'):
            adapted({}, fail=True)
        assert rules.rolling_features is kernel
        assert iterations.features is kernel
