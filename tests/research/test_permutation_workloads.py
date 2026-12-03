from dataclasses import replace

import numpy as np
import pandas as pd

from factorlab.experiments.permutation_workloads import _statistics, _replay
from factorlab.research.external_validation.replay import MarketPanel
from tests.research.causal_invariants import assert_history_equal


def _market():
    from factorlab.research.external_validation.config import DEFAULT_TICKERS
    dates = pd.bdate_range('2020-01-01', periods=320)
    rng = np.random.default_rng(91)
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(.0003, .01, (320, 8)), axis=0)),
                         index=dates, columns=DEFAULT_TICKERS)
    return MarketPanel(DEFAULT_TICKERS, close, close * .999, close * 1.01, close * .99,
                       close * 0 + 1e7, close.QQQ.rename('benchmark'), '', '')


def test_initial_wealth_drawdown_and_compounding():
    result = _statistics([-.2, .1])
    np.testing.assert_allclose(result['net_return'], -.12)
    np.testing.assert_allclose(result['negative_max_drawdown'], -.2)


def test_frozen_replay_future_perturbation(tmp_path):
    market = _market()
    definition = dict(strategies=['v179', 'v182'], execution={},
                      window=dict(name='causal', start=str(market.close.index[255].date()),
                                  end=str(market.close.index[-1].date()), default_omit_sndk=True))
    _replay(definition, market, tmp_path / 'original', 'full')
    cutoff = market.close.index[290]
    altered = {}
    for name in ('close', 'opening', 'high', 'low', 'volume'):
        frame = getattr(market, name).copy()
        frame.loc[frame.index > cutoff] *= 1.5
        altered[name] = frame
    benchmark = market.benchmark_close.copy()
    benchmark.loc[benchmark.index > cutoff] *= 1.5
    changed = replace(market, benchmark_close=benchmark, **altered)
    _replay(definition, changed, tmp_path / 'changed', 'full')
    for version in definition['strategies']:
        for name in ('daily', 'targets'):
            original = pd.read_parquet(tmp_path / 'original' / version / (name + '.parquet'))
            future = pd.read_parquet(tmp_path / 'changed' / version / (name + '.parquet'))
            assert_history_equal(original, future, cutoff)
