import json

import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_parallel import _load_inputs, bounded_results, stage_inputs


def setup_inputs(root, unit='ns'):
    index = pd.date_range('2024-01-01', periods=5, freq='h', tz='UTC').as_unit(unit)
    bars = {'A': pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000.), index=index)}
    funding = {'A': pd.DataFrame(dict(timestamp=[index[2]], rate=[.001], mark=[100.]))}
    rules = {'A': dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01')}
    definition = dict(contract=dict(execution=dict(fee_rate=.0005, slippage_bps=3, participation=1),
        portfolio=dict(initial_capital_usdt=10000, reserve_trigger_initial_capital_fraction=.1,
                       reserve_restore_initial_capital_fraction=.2)))
    stage_inputs(root/'inputs', bars, funding, rules, definition)
    target_root = root/'targets'
    target_root.mkdir()
    np.save(target_root/'index.npy', index[:1].asi8)
    np.save(target_root/'a.npy', np.array([[.4]]))
    common = dict(input_root=str(root/'inputs'), target_root=str(target_root), target_key='a',
        window=[index[0].isoformat(), (index[-1]+pd.Timedelta(hours=1)).isoformat()])
    return common, bars, funding, rules


def test_mapped_inputs_are_readonly_and_exact(tmp_path):
    _, bars, funding, rules = setup_inputs(tmp_path)
    loaded_bars, loaded_funding, loaded_rules, _ = _load_inputs(tmp_path/'inputs')
    pd.testing.assert_frame_equal(loaded_bars['A'], bars['A'], check_freq=False)
    pd.testing.assert_frame_equal(loaded_funding['A'], funding['A'])
    assert loaded_rules == rules
    assert not loaded_bars['A'].to_numpy().flags.writeable


def test_microsecond_staging_preserves_actual_instants(tmp_path):
    _, bars, funding, _ = setup_inputs(tmp_path, unit='us')
    loaded_bars, loaded_funding, _, _ = _load_inputs(tmp_path/'inputs')
    assert loaded_bars['A'].index.equals(bars['A'].index.as_unit('ns'))
    assert pd.DatetimeIndex(loaded_funding['A'].timestamp).equals(
        pd.DatetimeIndex(funding['A'].timestamp).as_unit('ns'))


def test_parallel_cost_scenarios_recompute_and_keep_task_identity(tmp_path):
    common, _, _, _ = setup_inputs(tmp_path)
    base = dict(fee_multiplier=1, slippage_multiplier=1, capacity_multiplier=1, fill_ratio=1, delay_bars=0)
    stress = dict(base, fee_multiplier=2, slippage_multiplier=2)
    tasks = [dict(common, id='base', case=base), dict(common, id='stress', case=stress)]
    results = {task['id']: result for task, result in bounded_results(tasks, 2)}
    assert set(results) == {'base', 'stress'}
    assert results['stress']['summary']['fees'] > results['base']['summary']['fees']
    assert results['stress']['summary']['net_return'] < results['base']['summary']['net_return']
