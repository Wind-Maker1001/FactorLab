from datetime import datetime, timedelta, timezone
import json

from factorlab.experiments.cross_strategy_workloads import run_cross_strategy
from factorlab.experiments.research_records import start_task, finish_task
from factorlab.experiments.tracker import ExperimentTracker


def test_new_allocation_records_bind_actual_results(tmp_path):
    inputs = tmp_path / 'inputs'
    inputs.mkdir()
    definition = dict(schema_version=1, qualification='CONDITIONAL_SYNTHETIC',
        timestamp_semantics='INTERVAL_START',
        protocol=dict(methods=['equal', 'minimum_variance'], lookback=8,
                      rebalance_every=4, bootstrap_paths=24, seed=17))
    origin = datetime(2024, 1, 1, tzinfo=timezone.utc)
    observations = []
    for index in range(48):
        start = origin + timedelta(days=index)
        observations.append(dict(timestamp=start.isoformat(),
            available_at=(start + timedelta(days=1)).isoformat(),
            **{'alpha@1': .001 + .002 * (index % 5 - 2),
               'beta@1': .0005 + .0015 * (index % 7 - 3)}))
    strategies = [dict(strategy_id=name, version='1', account_id='synthetic-account',
        currency='USD', calendar='UTC_CONTINUOUS', return_period='daily',
        evidence_status='SYNTHETIC') for name in ('alpha', 'beta')]
    (inputs / 'definition.json').write_text(json.dumps(definition))
    (inputs / 'data.json').write_text(json.dumps(dict(schema_version=1,
        strategies=strategies, observations=observations)))
    task = dict(id='allocation', entry='cross_strategy', parameters={},
        inputs=dict(definition='definition.json', data='data.json'), device='cpu',
        memory_budget_mb=1024, gpu_memory_limit_mb=None, timeout_seconds=120,
        outputs=['definition.json', 'study.json'])
    manifest = dict(schema_version=1, commit='a' * 40, timeout_seconds=180,
                    budget_cu=0, tasks=[task])
    manifest_path = inputs / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest))
    output = tmp_path / 'run'
    for identifier in ('first', 'second'):
        task = dict(manifest['tasks'][0], id=identifier)
        record = start_task(task, manifest, manifest_path, output, {})
        directory = output / identifier
        run_cross_strategy({k: manifest_path.parent / v for k, v in task['inputs'].items()}, directory)
        finish_task(record, directory, dict(state='SUCCEEDED'))
    tracker = ExperimentTracker(output / 'tracker', readonly=True)
    comparison = tracker.comparison_report(['first', 'second'])
    assert comparison['comparable']
    study = json.loads((output / 'first' / 'study.json').read_text())
    expected = {method + '/' + key: value
                for method, metrics in study['inference']['comparisons'].items()
                for key, value in metrics.items() if type(value) in (int, float)}
    assert expected
    for row in comparison['rows']:
        assert row['qualification'] == 'SYNTHETIC'
        assert row['portfolio_metrics'] == expected
    binding = comparison['binding']
    assert binding['evaluation']['protocol'] == study['protocol']
    assert binding['evaluation']['capital_definition']['initial_capital'] == study['protocol']['initial_capital']
    assert binding['evaluation']['windows']['equal'] == [study['methods']['equal']['daily'][i]['at'] for i in (0, -1)]
    assert binding['sample_hash']
