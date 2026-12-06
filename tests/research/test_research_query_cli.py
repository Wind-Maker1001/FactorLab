import json
import subprocess
import sys

from factorlab.experiments.tracker import ExperimentTracker
from tests.research.test_experiment_tracker import add, definition


def cli(*args):
    return subprocess.run([sys.executable, '-I', '-m', 'factorlab.experiments.research_batch',
                           *args, '--json'], capture_output=True, text=True, check=False)


def test_query_commands_preserve_financial_qualification_and_negative_result(tmp_path, definition):
    tracker = ExperimentTracker(tmp_path)
    definition['walk_forward']['qualification'] = 'DATA_LIMITED'
    tracker.create_experiment('e1', definition)
    add(tracker, 'failed', status='FAILED', portfolio_metrics={'net_return': -0.25})
    result = cli('results', '--tracker', str(tmp_path), '--status', 'FAILED', '--limit', '1')
    assert result.returncode == 0, result.stderr
    page = json.loads(result.stdout)
    record = page['records'][0]
    assert record['status'] == 'FAILED'
    assert record['portfolio_metrics']['net_return'] == -0.25
    assert record['financial_qualification']['qualification'] == 'DATA_LIMITED'
    result = cli('reproduce', 'failed', '--tracker', str(tmp_path))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['run']['command'] == ['python', 'research.py']


def test_json_argument_diagnostics_do_not_create_missing_tracker(tmp_path):
    root = tmp_path / 'absent'
    result = cli('results', '--tracker', str(root))
    assert result.returncode == 2
    assert json.loads(result.stdout)['errors'][0]['code'] == 'CLI_ARGUMENT_ERROR'
    assert not root.exists()


def test_json_plan_explains_resource_refusal(tmp_path):
    task = dict(id='risk', entry='gbm', parameters={}, inputs={}, device='cpu',
                memory_budget_mb=1, gpu_memory_limit_mb=None, timeout_seconds=30,
                outputs=['report.json'])
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps(dict(schema_version=1, commit='a' * 40,
                                       timeout_seconds=60, budget_cu=0, tasks=[task])))
    result = cli('plan', '--manifest', str(manifest))
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report['valid'] and not report['runnable']
    assert report['tasks'][0]['id'] == 'risk'
    assert report['tasks'][0]['diagnostics'][0]['code'] == 'RESOURCE_REFUSED'
    assert report['tasks'][0]['diagnostics'][0]['context']['memory_budget_mb'] == 1


def test_metadata_imports_do_not_load_numerical_research_environment():
    result = subprocess.run([sys.executable, '-I', '-c',
        "import sys; import factorlab.experiments.research_discovery; "
        "import factorlab.experiments.tracker; import factorlab.research.data_versions; "
        "assert not {'numpy','pandas','scipy','torch','matplotlib'} & sys.modules.keys()"],
        capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr

