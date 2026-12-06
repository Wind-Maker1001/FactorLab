import importlib.util
import json
from pathlib import Path

from factorlab.experiments.cross_strategy_workloads import run_cross_strategy
from factorlab.experiments.research_records import start_task, finish_task
from factorlab.experiments.tracker import ExperimentTracker


def test_new_allocation_records_bind_actual_results(tmp_path):
    spec = importlib.util.spec_from_file_location('acceptance', Path(__file__).parents[2] /
        'docs/validation/p22-06/acceptance.py')
    acceptance = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(acceptance)
    manifest_path = acceptance.controlled_manifest(tmp_path, 'a' * 40)
    manifest = json.loads(manifest_path.read_text())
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
