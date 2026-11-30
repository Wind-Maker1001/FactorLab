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
            (index[-1]+pd.Timedelta(hours=1)).isoformat()], case=case)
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
    effective = level or 'summary'
    assert all(row['output_policy']['level'] == effective for row in result['paths'])
    assert all(row['research_summary']['trades'] > 0 for row in result['paths'])
    if effective == 'summary':
        assert not (output/'captures').exists()
    else:
        capture = output/'captures'/'path-0'
        assert (capture/'daily.csv').exists()
        assert (capture/'fills.csv').exists()
        assert (capture/'audit.json').exists() == (effective == 'full')
        assert (capture/'targets.parquet').exists() == (effective == 'full')
        assert json.loads((capture/'output-policy.json').read_text())['complete_audit'] == (effective == 'full')
    from factorlab.research.cross_sectional_registered import run_registered
    with pytest.raises(ValueError, match='CPU-only'):
        run_registered(tmp_path/'definition.json', data, output, device='gpu', commit='a'*40)
