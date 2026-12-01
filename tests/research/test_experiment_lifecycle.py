"""Shared lifecycle failure receipts and immutable identity ownership."""
import pytest

from factorlab.experiments import ExperimentTracker
from factorlab.experiments.lifecycle import artifact_receipts, source_receipts, start_run


def definition():
    return dict(model='worker', parameters={}, factors=[], dataset={}, label={},
        windows=dict(train=None, validation=None, test=None), walk_forward={}, costs=None)


def start(tracker, **kwargs):
    return start_run(tracker, 'experiment', 'run', definition(),
        provenance=dict(code=dict(commit=None, tree=None), environment={'parent': True}),
        command=['python', 'worker.py'], **kwargs)


def test_source_receipts_support_installed_package_without_checkout(tmp_path):
    from factorlab.dataset.identity import file_hash
    from factorlab.experiments import lifecycle

    receipts = source_receipts(tmp_path)
    assert receipts['src/factorlab/experiments/lifecycle.py'] == file_hash(lifecycle.__file__)
    assert 'src/factorlab/research/workflow.py' in receipts
    assert all(name.endswith('.py') for name in receipts)


def test_parent_can_record_worker_failure_and_actual_environment(tmp_path):
    tracker = ExperimentTracker(tmp_path / 'tracker')
    recording = start(tracker)
    output = tmp_path / 'external-results'
    (output / 'nested').mkdir(parents=True)
    (output / 'nested' / 'failure.txt').write_text('worker timed out', encoding='utf-8')
    terminal = recording.finish(status='FAILED', environment={'worker': True},
        artifacts=artifact_receipts(output, recursive=True),
        validation={'reason': 'worker timeout'})
    run = terminal['payload']['run']
    assert tracker.get_run('run-start')['payload']['run']['status'] == 'RUNNING'
    assert run['status'] == 'FAILED'
    assert run['environment'] == {'worker': True}
    assert run['command'] == ['python', 'worker.py']
    assert run['prediction_metrics'] == run['portfolio_metrics'] == {}
    assert run['artifacts']['nested/failure.txt']['path'] == str((output / 'nested/failure.txt').resolve())
    assert tracker.reproduction('run', verify_artifacts=True)
    with pytest.raises(FileExistsError):
        recording.finish(status='SUCCEEDED')


def test_start_collision_does_not_create_unrelated_definition(tmp_path):
    tracker = ExperimentTracker(tmp_path)
    start(tracker)
    with pytest.raises(FileExistsError):
        start_run(tracker, 'other', 'run', definition(),
            provenance=dict(code=dict(commit=None, tree=None), environment={}), command=[])
    assert not (tracker.root / 'experiments/other.json').exists()


def test_reuse_requires_identical_definition(tmp_path):
    tracker = ExperimentTracker(tmp_path)
    tracker.create_experiment('experiment', dict(definition(), model='other'))
    with pytest.raises(ValueError, match='definition differs'):
        start(tracker, reuse_experiment=True)
    assert not (tracker.root / 'runs/run-start.json').exists()
