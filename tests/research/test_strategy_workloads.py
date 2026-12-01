"""Portable strategy workloads retain the independent engines' numerical contract."""
import json

import numpy as np
import pandas as pd
import pytest

from factorlab.experiments.strategy_workloads import (
    load_strategy_inputs, run_strategy_replay, run_tier2_mc, save_market_inputs,
    validate_strategy_parameters,
)
from factorlab.research.external_validation.config import DEFAULT_TICKERS, WindowSpec
from factorlab.research.external_validation.replay import (
    MarketPanel, FactorLabIndependentBacktester, build_signal_provider,
)


def inputs(tmp_path):
    dates = pd.bdate_range('2018-01-01', periods=330)
    rng = np.random.default_rng(1729)
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, .01, (330, 8)), axis=0)),
                         index=dates, columns=DEFAULT_TICKERS)
    market = MarketPanel(DEFAULT_TICKERS, close, close * .999, close * 1.01,
                         close * .99, close * 100000,
                         pd.Series(np.linspace(100, 120, 330), index=dates), 'synthetic', 'synthetic')
    window = WindowSpec('test', str(dates[300].date()), str(dates[-1].date()), '', '', 'development', True)
    root = tmp_path / 'inputs'
    save_market_inputs(market, window, root, strategies=('v69',),
                       calibration=dict(start=str(dates[0].date()), end=window.end, include_sndk=False))
    return root, market, window


@pytest.mark.parametrize('level', ['summary', 'standard', 'full'])
def test_replay_matches_engine(tmp_path, level):
    root, market, window = inputs(tmp_path)
    result = run_strategy_replay(root / 'definition.json', root / 'market.npz', tmp_path / 'out', output_level=level)
    direct = FactorLabIndependentBacktester().run(
        build_signal_provider('v69', market, package_dir=root, omit_sndk=True), market,
        window_name=window.name, start=window.start, end=window.end, output_level=level)
    assert {key: value for key, value in result['v69']['summary'].items() if key != 'input'} == {
        key: value for key, value in direct.summary.items() if key != 'input'}
    assert (tmp_path / 'out/v69/daily.parquet').exists() == (level != 'summary')
    assert (tmp_path / 'out/v69/targets.parquet').exists() == (level == 'full')
    assert json.loads((tmp_path / 'out/result.json').read_text())['v69']['signal_source'] == 'NATIVE_FL'


def test_all_native_strategies(tmp_path):
    root, _, _ = inputs(tmp_path)
    definition = json.loads((root / 'definition.json').read_text())
    definition['strategies'] = ['v69', 'v179', 'v182']
    (root / 'definition.json').write_text(json.dumps(definition))
    result = run_strategy_replay(root / 'definition.json', root / 'market.npz', tmp_path / 'all', output_level='summary')
    assert set(result) == {'v69', 'v179', 'v182'}
    assert all('NATIVE' in item['signal_source'] for item in result.values())


def test_numeric_roundtrip_and_unknown_fields(tmp_path):
    root, market, _ = inputs(tmp_path)
    _, loaded = load_strategy_inputs(root / 'definition.json', root / 'market.npz')
    pd.testing.assert_frame_equal(loaded.close, market.close, check_freq=False)
    definition = json.loads((root / 'definition.json').read_text())
    definition['package_dir'] = 'D:/untrusted'
    (root / 'definition.json').write_text(json.dumps(definition))
    with pytest.raises(ValueError, match='definition'):
        load_strategy_inputs(root / 'definition.json', root / 'market.npz')


@pytest.mark.parametrize('parameters', [dict(model='unknown'), dict(block_size=0),
                                        dict(block_size=True), dict(seed=-1), dict(workers=0)])
def test_invalid_tier2_controls(parameters):
    with pytest.raises(ValueError):
        validate_strategy_parameters('tier2_mc', parameters)


def test_tier2_real_engine(tmp_path):
    root, _, _ = inputs(tmp_path)
    result = run_tier2_mc(root / 'definition.json', root / 'market.npz', tmp_path / 'real', paths=2, steps=3)
    assert len(result['paths']) == 2
    assert set(result['paths'][0]) == {'v69', 'v179', 'v182'}
    assert all(np.isfinite(row[version]['net_return']) for row in result['paths']
               for version in ('v69', 'v179', 'v182'))


def test_tier2_uses_study_pool_and_fitted_history(tmp_path, monkeypatch):
    root, _, _ = inputs(tmp_path)
    from factorlab.research.external_validation import tier2_parallel
    captured = {}

    class Pool:
        def __init__(self, workers, calibrations):
            captured.update(workers=workers, calibrations=calibrations)
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def run(self, *args, **kwargs):
            captured.update(arguments=args, keywords=kwargs)
            return [{'v69': {'net_return': .1}, 'v179': {'net_return': .2}, 'v182': {'net_return': .3}}]

    monkeypatch.setattr(tier2_parallel, 'Tier2StudyPool', Pool)
    result = run_tier2_mc(root / 'definition.json', root / 'market.npz', tmp_path / 'out', paths=1, steps=2)
    assert captured['arguments'] == ('history', 'sync_mbb', 1, 1729)
    assert captured['calibrations']['history']['warmup_close'].shape == (252, 8)
    assert captured['keywords']['horizon'] == 2
    assert result['output_policy']['complete_audit'] is False
    with pytest.raises(ValueError, match='compact summary'):
        run_tier2_mc(root / 'definition.json', root / 'market.npz', tmp_path / 'bad', output_level='full')
