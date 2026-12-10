import subprocess
import types

import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from factorlab.errors import ConfigurationError
from factorlab.factors.registry_v2 import FactorDefinition, FactorRegistryV2
from factorlab.research.cross_sectional_factors import definitions, factors
from factorlab.research.feature_cache import FeatureCache
from factorlab.research.multi_mechanism_signals import candidates, target_weights_batch
from tests.research.test_research_feature_cache import panel, CONTEXT


def baseline_module(path):
    source = subprocess.check_output(['git', 'show', '345dde2:' + path], text=True)
    if path == 'src/factorlab/factors/registry_v2.py':
        # Adapt only the obsolete execution default; preserve frozen identity code.
        source = source.replace('expression_config=DiscoveryConfig()',
            'expression_config=DiscoveryConfig(development_start="2051-01-02", '
            'development_end="2051-06-30", seed=17)')
    module = types.ModuleType('frozen_reference')
    module.__package__ = 'factorlab.factors' if '/factors/' in path else 'factorlab.research'
    import sys
    sys.modules[module.__name__] = module
    exec(compile(source, path, 'exec'), module.__dict__)
    return module


def test_frozen_42_formulas_and_24_candidates_exact():
    data = panel()
    close = data.field('close')
    eligible = close.notna()
    old = baseline_module('src/factorlab/research/cross_sectional_factors.py')
    expected = old.factors(data, eligible, old.definitions())
    actual = factors(data, eligible, definitions())
    for name in expected:
        if name.startswith(('beta_', 'residual_reversal_', 'idiosyncratic_volatility_')):
            # Corrected central moments are not bitwise Pandas uncentered moments.
            assert_frame_equal(actual[name], expected[name], rtol=5e-12, atol=1e-15)
        else:
            assert_frame_equal(actual[name], expected[name], check_exact=True)
    old = baseline_module('src/factorlab/research/multi_mechanism_signals.py')
    funding = close * 0 - .001
    expected = old.target_weights_batch(close, old.candidates(), funding)
    actual = target_weights_batch(close, candidates(), funding)
    for name in expected:
        assert_frame_equal(actual[name], expected[name], rtol=5e-12, atol=1e-15)
        assert_frame_equal(actual[name].eq(0), expected[name].eq(0), check_exact=True)


def test_alpha_scores_frozen_reference():
    from factorlab.research.alpha_discovery import mechanism_scores
    data = panel()
    eligible = data.field('close').notna()
    old = baseline_module('src/factorlab/research/alpha_discovery.py')
    expected = old.mechanism_scores(data, eligible)
    actual = mechanism_scores(data, eligible)
    for name in expected[0]:
        if name in ('residual_continuation', 'isolated_liquidity_reversal', 'residual_reversal_24'):
            assert_frame_equal(actual[0][name], expected[0][name], rtol=5e-12, atol=1e-15)
        else:
            assert_frame_equal(actual[0][name], expected[0][name], check_exact=True)
    for position, (before, after) in enumerate(zip(expected[1:], actual[1:])):
        if position == 1:
            assert_frame_equal(before, after, rtol=5e-12, atol=1e-15)
        elif isinstance(before, pd.DataFrame):
            assert_frame_equal(before, after, check_exact=True)
        else:
            pd.testing.assert_series_equal(before, after, check_exact=True)


def test_array_rolling_reference_and_cpu_policy():
    import numpy as np
    from factorlab.compute.rolling import rolling, resolve_rolling
    from factorlab.compute.config import ComputeConfig
    from factorlab.compute.backend import ComputeUnavailableError
    values = np.random.default_rng(1502).normal(size=(100, 3))
    values[5, 1] = np.nan
    values[8, 2] = np.inf
    for operation in ('mean', 'var', 'sum', 'min', 'max'):
        for minimum in (0, 10):
            actual = rolling(values, 10, operation, minimum)
            expected = rolling(values, 10, operation, minimum, backend='pandas-reference')
            np.testing.assert_array_equal(actual, expected)
    assert resolve_rolling(ComputeConfig()).backend == 'pandas-compiled-rolling'
    with pytest.raises(ComputeUnavailableError):
        resolve_rolling(ComputeConfig(device='gpu'))


def test_scoped_source_reuse_and_snapshot_isolation(tmp_path):
    from factorlab.research.cross_sectional_data import ResearchPreparation, PreparedMarketPanel
    from factorlab.research.data_versions import DataVersionStore
    from tests.research.test_research_data_versions import source
    store = DataVersionStore(tmp_path / 'store')
    first = store.update(source(tmp_path, 'a', ['2025-01-31T23:00Z']))
    second = store.update(source(tmp_path, 'b', ['2025-02-01T00:00Z']))
    with ResearchPreparation() as scope:
        before = scope.load(store.root, first['version_id'])
        after = scope.load(store.root, second['version_id'])
        assert scope.stats['partition_hits'] >= 2
        before.bars['BTCUSDT'].iloc[0, 0] = 99
        assert after.bars['BTCUSDT'].iloc[0, 0] == 1
        snapshot = PreparedMarketPanel(after, ('close',))
        after.bars['BTCUSDT'].loc[:, 'close'] = 77
        borrowed = snapshot.field('close')
        borrowed.iloc[0, 0] = 33
        assert snapshot.field('close').iloc[0, 0] == 1
    assert not scope._partitions


def test_registry_market_contract_and_daily_identity():
    old = baseline_module('src/factorlab/factors/registry_v2.py')
    for name in old._BUILTINS:
        assert FactorDefinition.builtin(name).definition_hash == old.FactorDefinition.builtin(name).definition_hash
    registry = FactorRegistryV2()
    definition = FactorDefinition.market('momentum_24')
    registry.register(definition)
    snapshot = registry.freeze()
    with pytest.raises(ConfigurationError, match='compute_market'):
        snapshot.compute(None, [definition.ref], calendar=[])
    with pytest.raises(ConfigurationError, match='security shards'):
        snapshot.compute_chunked(None, [definition.ref], calendar=[], output_dir='unused')
    with pytest.raises(ConfigurationError, match='Unknown hourly'):
        FactorDefinition.market('future_return')
    from dataclasses import replace
    with pytest.raises(ConfigurationError, match='metadata/identity'):
        FactorRegistryV2().register(replace(definition, lookback=1))
    assert FactorDefinition.market('deviation_24').lookback is None


def test_legacy_single_artifact_read(tmp_path):
    old = baseline_module('src/factorlab/research/feature_cache.py')
    data = panel(1000).field('close')
    calculate = lambda inputs: inputs['close'].rolling(24).mean()
    before = old.FeatureCache(tmp_path, dataset_version='v1', context=CONTEXT)
    expected = before.session({'close': data}).get('legacy', {}, calculate, lookback=24)
    cache = FeatureCache(tmp_path, dataset_version='v1', context=CONTEXT)
    def forbidden(_):
        raise AssertionError('legacy exact hit must not recompute')
    actual = cache.session({'close': data}).get('legacy', {}, forbidden, lookback=24)
    assert_frame_equal(actual, expected, check_exact=True)
    assert cache.stats['disk_hits'] == 1


def test_funding_rank_boundaries_and_neighboring_prices_exact():
    import numpy as np
    from factorlab.factors.market import _calculate_factors
    old = baseline_module('src/factorlab/research/cross_sectional_factors.py')
    index = pd.date_range('2025-01-01', periods=750, freq='h', tz='UTC')
    close = pd.DataFrame(np.tile(np.linspace(90, 110, len(index))[:, None], (1, 10)), index=index)
    known = close * 0 + np.arange(10)
    inputs = {field: close.copy() for field in ('close', 'high', 'low', 'volume', 'quote_volume')}
    inputs.update(known=known, cumulative=known.cumsum(), eligible=close.notna())
    specs = [s for s in definitions() if s['kind'] in ('funding_extreme', 'extreme_reversal')]
    for direction in (-np.inf, np.inf):
        inputs['close'].iloc[-1] = np.nextafter(inputs['close'].iloc[-1].to_numpy(), direction)
        expected = old._calculate_factors(inputs, specs, {})
        actual = _calculate_factors(inputs, specs, {})
        for name in expected:
            assert_frame_equal(actual[name], expected[name], check_exact=True)
    assert actual['funding_extreme'].iloc[-1, 0] == -.4
    assert actual['funding_extreme'].iloc[-1, 8] == .4
    assert actual['funding_extreme'].iloc[-1, 7] == 0


def test_incremental_references_immutable_prefix(tmp_path):
    data = panel(2600).field('close')
    def calculate(inputs):
        return inputs['close'].rolling(24).mean()
    first = FeatureCache(tmp_path, dataset_version='v1', context=CONTEXT)
    first.session({'close': data.iloc[:2300]}).get('rolling', {}, calculate, lookback=24)
    import json
    heads = list(tmp_path.glob('*/head.json'))
    directory = heads[0].parent
    key = json.loads(heads[0].read_text())['key']
    before = json.loads((directory / (key + '.json')).read_text())
    second = FeatureCache(tmp_path, dataset_version='v2', context=CONTEXT)
    actual = second.session({'close': data}).get('rolling', {}, calculate, lookback=24)
    key = json.loads(heads[0].read_text())['key']
    after = json.loads((directory / (key + '.json')).read_text())
    assert after['partitions'][0] == before['partitions'][0]
    assert second.stats['written_bytes'] < first.stats['written_bytes']
    assert_frame_equal(actual, calculate({'close': data}), rtol=1e-10, atol=1e-12)
