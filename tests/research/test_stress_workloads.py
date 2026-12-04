import json

import numpy as np
import pandas as pd
import pytest

from factorlab.experiments.stress_workloads import run_strategy_stress, validate_inputs


@pytest.fixture
def portable_inputs(tmp_path):
    dates = pd.date_range('2024-01-01', periods=80, tz='UTC')
    prices = 100 * np.exp(np.cumsum(np.sin(np.arange(80)) * .004))
    pd.DataFrame(dict(open=prices, high=prices*1.01, low=prices*.99,
        close=prices, volume=10000.), index=dates).to_parquet(tmp_path/'bars.parquet')
    pd.DataFrame({'A': .5}, index=dates[::5]).to_parquet(tmp_path/'weights.parquet')
    (tmp_path/'rules.json').write_text(json.dumps({'A': dict(stepSize='.01', minQty='.01',
        minNotional='1', tickSize='.01')}), encoding='utf-8')
    spec = dict(schema_version=1, qualification='SYNTHETIC_SOFTWARE_ONLY',
        study=dict(seed=19, workers=1, memory_mb=1024, repetitions=100,
            scenarios=[dict(name='baseline', seed=19), dict(name='fees', seed=19,
                components=[dict(kind='fees', value=2, unit='multiplier')])]),
        strategies=dict(native=dict(type='funding_carry', estimand='fixed_intent', bars={'A':'bars'},
            weights='weights', funding={}, rules='rules', start=str(dates[0]), end=str(dates[-1]),
            execution={}, annualization=365)))
    (tmp_path/'definition.json').write_text(json.dumps(spec), encoding='utf-8')
    return {name: tmp_path/file for name, file in dict(definition='definition.json',
        bars='bars.parquet', weights='weights.parquet', rules='rules.json').items()}


def test_real_native_stress_preserves_qualification_and_full_runs(portable_inputs, tmp_path):
    spec, study = validate_inputs(portable_inputs)
    assert study.workers == 1
    result = run_strategy_stress(portable_inputs, tmp_path/'output')
    assert result['entry'] == 'strategy_stress'
    assert result['qualification'] == spec['qualification']
    assert result['all_required_completed'], result['runs']
    assert len(result['runs']) == 2
    saved = json.loads((tmp_path/'output/study/study.json').read_text())
    assert saved['evidence'] == saved['qualification'] == spec['qualification']
    assert result['runs'][0]['metrics'] != result['runs'][1]['metrics']
    for scenario in ('baseline', 'fees'):
        assert not pd.read_parquet(tmp_path/f'output/study/native/0/{scenario}/daily.parquet').empty
        assert (tmp_path/f'output/study/native/0/{scenario}/fills.parquet').is_file()


def test_real_native_grid(portable_inputs, tmp_path):
    from factorlab.experiments.grid_paper import deterministic_bars
    pd.DataFrame(deterministic_bars()).to_parquet(portable_inputs['bars'])
    portable_inputs['rules'].write_text(json.dumps(dict(quantity_unit='1', step_size='.1',
        tick_size='.1', min_quantity='.1', min_notional='1')))
    path = portable_inputs['definition']
    spec = json.loads(path.read_text())
    spec['strategies'] = dict(grid=dict(type='grid', bars='bars', rules='rules', annualization=365,
        config=dict(lower=80, upper=120, levels=4, initial_cash=1000, initial_inventory=0,
            initial_price=100, quantity=2, atr_window=2, max_inventory=100,
            max_cash_committed=1000, max_drawdown=1, fee_bps=0, slippage_bps=0, breakout='pause'),
        execution=dict(capital=1000, fee_rate='.001', slippage='.001', participation='.05')))
    path.write_text(json.dumps(spec))
    inputs = {key: value for key, value in portable_inputs.items() if key != 'weights'}
    result = run_strategy_stress(inputs, tmp_path/'grid-output')
    assert result['all_required_completed'], result['runs']
    assert len(result['runs']) == 2


def test_fixed_grid_schedule_rejects_market_recomputation():
    from factorlab.research.strategy_stress.adapters import GridReplayAdapter
    from factorlab.research.strategy_stress.scenarios import Scenario, StressComponent
    adapter = GridReplayAdapter([], None, None, execution={},
        budget_schedule=pd.DataFrame(), seed_prices=[100.] * 25)
    assert adapter.validate_capabilities(Scenario(name='fees', components=(
        StressComponent(kind='fees', value=2., unit='multiplier'),))) == ()
    reasons = adapter.validate_capabilities(Scenario(name='volatility', components=(
        StressComponent(kind='volatility', value=2., unit='multiplier'),)))
    assert reasons


@pytest.mark.parametrize('version', ['v69', 'v179', 'v182'])
def test_real_native_independent(portable_inputs, tmp_path, version):
    from factorlab.experiments.strategy_workloads import save_market_inputs
    from factorlab.research.external_validation.config import DEFAULT_TICKERS, WindowSpec
    from factorlab.research.external_validation.replay import MarketPanel
    dates = pd.bdate_range('2018-01-01', periods=330)
    rng = np.random.default_rng(1729)
    close = pd.DataFrame(100*np.exp(np.cumsum(rng.normal(0, .01, (330, 8)), axis=0)),
        index=dates, columns=DEFAULT_TICKERS)
    market = MarketPanel(DEFAULT_TICKERS, close, close*.999, close*1.01, close*.99,
        close*100000, pd.Series(np.linspace(100, 120, 330), index=dates), 'synthetic', 'synthetic')
    window = WindowSpec('test', str(dates[300].date()), str(dates[-1].date()), '', '', 'development', True)
    root = tmp_path/'equity'
    save_market_inputs(market, window, root, strategies=(version,))
    spec = json.loads(portable_inputs['definition'].read_text())
    spec['strategies'] = dict(equity=dict(type='independent', version=version,
        source_definition='source_definition', data='data', annualization=252))
    portable_inputs['definition'].write_text(json.dumps(spec))
    inputs = dict(definition=portable_inputs['definition'], source_definition=root/'definition.json', data=root/'market.npz')
    result = run_strategy_stress(inputs, tmp_path/'equity-output')
    assert result['all_required_completed'], result['runs']
    assert len(result['runs']) == 2
    assert result['runs'][0]['metrics'] != result['runs'][1]['metrics']
    spec['strategies']['equity']['version'] = 'v182' if version != 'v182' else 'v69'
    portable_inputs['definition'].write_text(json.dumps(spec))
    with pytest.raises(ValueError, match='source definition'):
        validate_inputs(inputs)


def test_case_insensitive_artifact_collision(portable_inputs):
    path = portable_inputs['definition']
    spec = json.loads(path.read_text())
    spec['strategies']['NATIVE'] = spec['strategies']['native']
    path.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match='Case-insensitive'):
        validate_inputs(portable_inputs)
    del spec['strategies']['NATIVE']
    spec['study']['scenarios'].append(dict(name='FEES', seed=19))
    path.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match='Case-insensitive'):
        validate_inputs(portable_inputs)


def test_exact_closure_and_worker_admission(portable_inputs):
    with pytest.raises(ValueError, match='closure'):
        validate_inputs(portable_inputs | {'unused': portable_inputs['bars']})
    path = portable_inputs['definition']
    spec = json.loads(path.read_text())
    spec['study'].update(workers=17, memory_mb=16384)
    path.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match='<=16'):
        validate_inputs(portable_inputs)


def test_fixed_intent_must_be_explicit(portable_inputs):
    path = portable_inputs['definition']
    spec = json.loads(path.read_text())
    spec['strategies']['native']['estimand'] = 'strategy'
    path.write_text(json.dumps(spec))
    with pytest.raises(ValueError, match='fixed_intent'):
        validate_inputs(portable_inputs)
