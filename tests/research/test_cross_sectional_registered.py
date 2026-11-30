import json

import numpy as np
import pandas as pd
import pytest

from factorlab.dataset.identity import file_hash
from factorlab.experiments.research_batch import execute_task
from factorlab.research.cross_sectional_parallel import replay_task


@pytest.mark.parametrize('level', [None, 'summary', 'standard', 'full'])
def test_registered_cpu_bundle_replays_distinct_cost_paths(tmp_path, monkeypatch, level):
    index = pd.date_range('2024-01-01', periods=6, freq='h', tz='UTC')
    data = tmp_path/'panel.npz'
    bars = np.column_stack([np.full(6, 100.)]*4+[np.full(6, 10000.)])
    np.savez(data, timestamps=index.asi8, bars_A=bars,
             funding_A=np.array([[index[3].value//1000000, .001, 100.]]),
             target_timestamps=index[:1].asi8, targets_a=np.array([[.4]]))
    base = dict(fee_multiplier=1, slippage_multiplier=1, capacity_multiplier=1,
                fill_ratio=1, delay_bars=0)
    definition = dict(status='FROZEN', code_commit='a'*40, data_sha256=file_hash(data),
        symbols=['A'], rules={'A': dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01')},
        contract=dict(execution=dict(fee_rate=.0005, slippage_bps=3, participation=1),
            portfolio=dict(initial_capital_usdt=10000, reserve_trigger_initial_capital_fraction=.1,
                           reserve_restore_initial_capital_fraction=.2)),
        replays=[dict(id=name, target_key='a', window=[index[0].isoformat(),
            (index[-1]+pd.Timedelta(hours=1)).isoformat()], case=case, capture_details=name == 'base')
            for name, case in [('base', base), ('cost', dict(base, fee_multiplier=2))]])
    (tmp_path/'definition.json').write_text(json.dumps(definition))
    def serial(tasks, workers):
        for task in tasks:
            yield task, replay_task(task)
    monkeypatch.setattr('factorlab.research.cross_sectional_registered.bounded_results', serial)
    task = dict(entry='multi_mechanism', parameters=dict(stage='cross_sectional_replay', workers=1),
                inputs=dict(definition='definition.json', data='panel.npz'))
    if level is not None:
        task['parameters']['output_level'] = level
    output = tmp_path/'output'
    output.mkdir()
    execute_task(task, 'cpu', output, tmp_path, 'a'*40)
    result = json.loads((output/'cross-sectional-replays.json').read_text())
    assert [row['id'] for row in result['paths']] == ['base', 'cost']
    assert result['paths'][1]['summary']['fees'] > result['paths'][0]['summary']['fees']
    expected_levels = ['full', 'summary'] if level is None else [level, level]
    assert [row['output_policy']['level'] for row in result['paths']] == expected_levels
    assert all(row['research_summary']['trades'] > 0 for row in result['paths'])
    if level == 'summary':
        assert not (output/'captures').exists()
    else:
        capture = output/'captures'/('0' if level is None else 'path-0')
        daily = pd.read_csv(capture/'daily.csv')
        fills = pd.read_csv(capture/'fills.csv')
        assert daily.iloc[-1].funding < 0
        assert len(fills) >= 2
        complete = level in (None, 'full')
        assert (capture/'audit.json').exists() == complete
        assert (capture/'targets.parquet').exists() == complete
        assert json.loads((capture/'output-policy.json').read_text())['complete_audit'] == complete
        if level is None:
            assert not (output/'captures/1').exists()
        else:
            assert (output/'captures/path-1/daily.csv').exists()
    from factorlab.research.cross_sectional_registered import run_registered
    with pytest.raises(ValueError, match='CPU-only'):
        run_registered(tmp_path/'definition.json', data, output, device='gpu', commit='a'*40)
