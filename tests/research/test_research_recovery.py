"""Immutable task-level recovery evidence."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from factorlab.experiments.research_records import finish_task, start_task
from factorlab.experiments.research_recovery import (
    batch_ownership, installed_identity, task_attempt, task_identity,
)


@pytest.fixture
def submission(tmp_path):
    manifest_path = tmp_path / 'submission.json'
    data = tmp_path / 'data.json'
    data.write_text('{}', encoding='utf-8')
    task = dict(id='simulation', entry='gbm',
                parameters=dict(paths=8, steps=2, assets=1, batch_size=4, seed=42),
                inputs=dict(data='data.json'), device='cpu', memory_budget_mb=256,
                gpu_memory_limit_mb=None, timeout_seconds=10,
                outputs=['report.json', 'nested/result.json'])
    manifest = dict(schema_version=1, commit='a' * 40, timeout_seconds=30,
                    budget_cu=0, tasks=[task])
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    output = tmp_path / 'output'
    output.mkdir()
    return task, manifest, manifest_path, output


def identity_for(submission, code=None):
    task, manifest, path, _ = submission
    return task_identity(task, manifest, path, code or dict(commit='a' * 40), {})


def start(submission, identity, *, resume=False):
    task, manifest, path, output = submission
    attempt = task_attempt(output, task, identity, resume=resume)
    record = start_task(task, manifest, path, output, {},
                        attempt_id=attempt.attempt_id, directory=attempt.directory,
                        recovery_identity=identity)
    attempt.directory.mkdir()
    return attempt, record


def complete(attempt, record):
    (attempt.directory / 'report.json').write_text('{}', encoding='utf-8')
    (attempt.directory / 'nested').mkdir()
    (attempt.directory / 'nested/result.json').write_text('[1]', encoding='utf-8')
    return finish_task(record, attempt.directory, dict(id='simulation', state='SUCCEEDED'))


def test_reuses_verified_success_without_changing_receipts(submission):
    identity = identity_for(submission)
    attempt, record = start(submission, identity)
    complete(attempt, record)
    evidence = {p: p.read_bytes() for p in (submission[3] / 'tracker').rglob('*.json')}
    resumed = task_attempt(submission[3], submission[0], identity, resume=True)
    assert resumed.reused
    assert resumed.attempt_id == 'simulation'
    assert resumed.directory == attempt.directory
    assert resumed.outcome['tracker']['run_id'] == 'simulation'
    assert all(p.read_bytes() == content for p, content in evidence.items())


@pytest.mark.parametrize('damage', ['missing', 'changed', 'receipt_missing'])
def test_invalid_outputs_get_fresh_immutable_attempt(submission, damage):
    identity = identity_for(submission)
    attempt, record = start(submission, identity)
    if damage == 'receipt_missing':
        finish_task(record, attempt.directory, dict(id='simulation', state='FAILED'))
    else:
        complete(attempt, record)
        path = attempt.directory / 'nested/result.json'
        if damage == 'missing':
            path.unlink()
        else:
            path.write_text('[2]', encoding='utf-8')
    terminal = record.tracker.get_run('simulation')
    resumed = task_attempt(submission[3], submission[0], identity, resume=True)
    assert not resumed.reused
    assert resumed.attempt_id == 'simulation-attempt-2'
    assert record.tracker.get_run('simulation') == terminal


def test_failed_attempt_log_and_receipts_survive_successful_retry(submission):
    identity = identity_for(submission)
    first, failed_record = start(submission, identity)
    log = first.directory / 'failure.log'
    log.write_text('original failure', encoding='utf-8')
    finish_task(failed_record, first.directory, dict(id='simulation', state='FAILED'))
    original_start = failed_record.tracker.get_run('simulation-start')
    original_failure = failed_record.tracker.get_run('simulation')
    retry, record = start(submission, identity, resume=True)
    assert retry.directory != first.directory
    assert retry.attempt_id == 'simulation-attempt-2'
    complete(retry, record)
    resumed = task_attempt(submission[3], submission[0], identity, resume=True)
    assert resumed.reused
    assert resumed.directory == retry.directory
    assert resumed.attempt_id == retry.attempt_id
    assert log.read_text(encoding='utf-8') == 'original failure'
    assert failed_record.tracker.get_run('simulation-start') == original_start
    assert failed_record.tracker.get_run('simulation') == original_failure
    assert original_failure['payload']['run']['status'] == 'FAILED'


def test_orphaned_start_is_preserved_and_retry_can_finish(submission):
    identity = identity_for(submission)
    _, first = start(submission, identity)
    original = first.tracker.get_run('simulation-start')
    attempt, record = start(submission, identity, resume=True)
    assert attempt.orphaned_attempts == ('simulation',)
    assert record.run_id == 'simulation-attempt-2'
    complete(attempt, record)
    resumed = task_attempt(submission[3], submission[0], identity, resume=True)
    assert resumed.reused and resumed.attempt_id == record.run_id
    assert first.tracker.get_run('simulation-start') == original
    assert not (first.tracker.root / 'runs/simulation.json').exists()


@pytest.mark.parametrize('change', ['input', 'manifest', 'code'])
def test_identity_changes_are_rejected(submission, change):
    identity = identity_for(submission)
    start(submission, identity)
    task, manifest, path, output = submission
    code = None
    if change == 'input':
        (path.parent / 'data.json').write_text('{"changed": true}', encoding='utf-8')
    elif change == 'manifest':
        manifest['timeout_seconds'] += 1
    else:
        code = dict(commit='b' * 40)
    changed = identity_for(submission, code)
    assert changed != identity
    with pytest.raises(ValueError, match='identity differs'):
        task_attempt(output, task, changed, resume=True)


def test_success_cannot_be_published_with_incomplete_declared_outputs(submission):
    attempt, record = start(submission, identity_for(submission))
    (attempt.directory / 'report.json').write_text('{}', encoding='utf-8')
    with pytest.raises(FileNotFoundError, match='nested/result.json'):
        finish_task(record, attempt.directory, dict(id='simulation', state='SUCCEEDED'))
    assert not (record.tracker.root / 'runs/simulation.json').exists()


def test_exclusive_controller_ownership(submission):
    with batch_ownership(submission[3]):
        with pytest.raises(RuntimeError, match='active owner'):
            with batch_ownership(submission[3]):
                pytest.fail('second owner entered')
    with batch_ownership(submission[3]):
        pass


def test_existing_attempt_requires_resume(submission):
    identity = identity_for(submission)
    start(submission, identity)
    with pytest.raises(FileExistsError):
        task_attempt(submission[3], submission[0], identity)


def test_legacy_receipts_are_preserved_but_not_reused(submission):
    task, manifest, path, output = submission
    record = start_task(task, manifest, path, output, {})
    directory = output / task['id']
    directory.mkdir()
    finish_task(record, directory, dict(id=task['id'], state='FAILED'))
    resumed = task_attempt(output, task, identity_for(submission), resume=True)
    assert resumed.attempt_id == 'simulation-attempt-2'
    assert not resumed.reused


def test_attempt_numbers_skip_declared_task_ids(submission):
    task, manifest, _, output = submission
    manifest['tasks'].append(dict(task, id='simulation-attempt-2'))
    identity = identity_for(submission)
    start(submission, identity)
    resumed = task_attempt(output, task, identity, resume=True)
    assert resumed.attempt_id == 'simulation-attempt-3'


@pytest.fixture
def external_provider(submission, monkeypatch):
    from factorlab.experiments import workload_registry

    provider = dict(name='synthetic-provider', version='1.0', record='old-build',
                    direct_url=None, requirement='synthetic-runtime==1.0', actual='1.0',
                    entry_value='synthetic_provider:workloads')
    workload = workload_registry.Workload(
        parameters=frozenset(), defaults={}, validate_parameters=lambda _: None,
        input_contract=lambda _: {}, validate_inputs=lambda _: None,
        admit=lambda *_: {}, execute=lambda *_: {}, requirements=())

    def entry_points(**_):
        from dataclasses import replace
        definition = replace(workload, requirements=(provider['requirement'],))
        distribution = SimpleNamespace(
            metadata={'Name': provider['name']}, version=provider['version'],
            read_text=lambda name: provider['record'] if name == 'RECORD' else provider['direct_url'])
        return [SimpleNamespace(name='synthetic', value=provider['entry_value'],
                                dist=distribution,
                                load=lambda: lambda: {'synthetic_scale': definition})]

    monkeypatch.setattr(workload_registry.metadata, 'entry_points', entry_points)
    monkeypatch.setattr(workload_registry.metadata, 'version', lambda _: provider['actual'])
    submission[0]['entry'] = 'synthetic_scale'
    return provider


@pytest.mark.parametrize(('field', 'changed'), [
    ('name', 'replacement-provider'), ('version', '2.0'), ('record', 'new-build'),
    ('direct_url', '{"url": "file:///changed-build"}'),
    ('entry_value', 'replacement_provider:workloads'),
    ('requirement', 'replacement-runtime==1.0'),
])
def test_success_is_not_reused_after_external_provider_changes(submission, external_provider,
                                                              field, changed):
    identity = identity_for(submission)
    attempt, record = start(submission, identity)
    complete(attempt, record)
    assert task_attempt(submission[3], submission[0], identity_for(submission), resume=True).reused
    external_provider[field] = changed
    with pytest.raises(ValueError, match='identity differs'):
        task_attempt(submission[3], submission[0], identity_for(submission), resume=True)
    assert record.tracker.get_run('simulation')['payload']['run']['status'] == 'SUCCEEDED'


def test_success_recovery_validates_external_worker_pins(submission, external_provider):
    attempt, record = start(submission, identity_for(submission))
    complete(attempt, record)
    external_provider['actual'] = '2.0'
    with pytest.raises(ValueError, match='Unsatisfied workload worker requirement'):
        task_attempt(submission[3], submission[0], identity_for(submission), resume=True)


def test_installed_identity_captures_build_and_package_sources():
    identity = installed_identity(dict(commit='a' * 40))
    assert identity['build']['commit'] == 'a' * 40
    assert 'src/factorlab/experiments/research_recovery.py' in identity['sources']
