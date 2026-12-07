"""Two-lane execution and immutable cloud collection contracts."""
import json
from threading import Event
import subprocess

import pytest

from factorlab.experiments import research_dispatch as dispatch


@pytest.fixture
def submission(tmp_path, monkeypatch):
    task = dict(id='local', entry='bootstrap', parameters={}, inputs={'returns': 'returns.npz'},
                device='cpu', memory_budget_mb=512, gpu_memory_limit_mb=None,
                timeout_seconds=30, outputs=['report.json', 'samples.npz'])
    manifest = dict(schema_version=1, commit='a'*40, timeout_seconds=1800,
                    budget_cu=2, tasks=[task, dict(task, id='remote', device='colab')])
    source = tmp_path/'manifest.json'
    source.write_text(json.dumps(manifest))
    (tmp_path/'returns.npz').write_bytes(b'declared')
    monkeypatch.setattr(dispatch, 'probe_resources', lambda **kw: {})
    monkeypatch.setattr(dispatch, 'admission_task', lambda task, root: task)
    monkeypatch.setattr(dispatch, 'select_task', lambda task, *a: dict(device=task['device']))
    return source, tmp_path/'result'


@pytest.mark.parametrize('failed_lane', [None, 'local', 'cloud'])
def test_lanes_overlap_and_independent_failure(submission, monkeypatch, failed_lane):
    source, output = submission
    local_started, cloud_started = Event(), Event()
    def local(*args, **kwargs):
        local_started.set()
        assert cloud_started.wait(5), 'Cloud waited for local completion'
        if failed_lane == 'local':
            raise RuntimeError('local failure')
        return dict(state='SUCCEEDED', outcomes=[dict(id='local', state='SUCCEEDED')])
    def cloud(command, **kwargs):
        cloud_started.set()
        assert local_started.wait(5)
        if failed_lane == 'cloud':
            raise subprocess.CalledProcessError(1, command)
    monkeypatch.setattr(dispatch, 'run_batch', local)
    monkeypatch.setattr(dispatch.subprocess, 'run', cloud)
    monkeypatch.setattr(dispatch, 'collect_cloud', lambda *a: dict(batch=dict(state='SUCCEEDED'))
                        if failed_lane != 'cloud' else {})
    report = dispatch.dispatch(source, output, wheel=source, wsl_distro='Ubuntu', parallel=True)
    assert report['state'] == ('SUCCEEDED' if failed_lane is None else 'PARTIAL')
    if failed_lane:
        assert report[failed_lane]['state'] == 'FAILED'
        assert report['cloud' if failed_lane == 'local' else 'local']['state'] == 'SUCCEEDED'
    assert json.loads((output/'state.json').read_text()) == report


def test_controller_failure_not_hidden_by_successful_numerical_batch(submission, monkeypatch):
    source, output = submission
    monkeypatch.setattr(dispatch, 'run_batch', lambda *a, **kw: dict(state='SUCCEEDED'))
    def failed(command, **kwargs):
        raise subprocess.CalledProcessError(1, command)
    monkeypatch.setattr(dispatch.subprocess, 'run', failed)
    monkeypatch.setattr(dispatch, 'collect_cloud', lambda *a: dict(
        batch=dict(state='SUCCEEDED'), controller=dict(released=False, budget_state='unsettled')))
    report = dispatch.dispatch(source, output, wheel=source, wsl_distro='Ubuntu', parallel=True)
    assert report['cloud']['state'] == 'FAILED'
    assert report['state'] == 'PARTIAL'


def test_refused_local_admission_does_not_block_cloud(submission, monkeypatch):
    source, output = submission
    def refused(*args):
        raise dispatch.ResourceRefusal('CPU capacity')
    monkeypatch.setattr(dispatch, 'select_task', refused)
    monkeypatch.setattr(dispatch, 'run_batch', lambda *a, **kw: dict(state='FAILED'))
    calls = []
    monkeypatch.setattr(dispatch, 'collect_cloud', lambda *a: dict(batch=dict(state='SUCCEEDED')))
    monkeypatch.setattr(dispatch.subprocess, 'run', lambda *a, **kw: calls.append(a))
    report = dispatch.dispatch(source, output, wheel=source, wsl_distro='Ubuntu', parallel=True)
    assert report['state'] == 'PARTIAL' and report['cloud']['state'] == 'SUCCEEDED'
    assert len(calls) == 1


def test_controller_cleanup_without_batch_is_not_workload_success(submission, monkeypatch):
    source, output = submission
    monkeypatch.setattr(dispatch, 'run_batch', lambda *a, **kw: dict(state='SUCCEEDED'))
    monkeypatch.setattr(dispatch.subprocess, 'run', lambda *a, **kw: None)
    report = dispatch.dispatch(source, output, wheel=source, wsl_distro='Ubuntu', parallel=True)
    assert report['cloud']['state'] == 'FAILED'
    assert report['cloud']['reason'] == 'NO_COLLECTED_BATCH'
    assert report['state'] == 'PARTIAL'


def test_resume_repairs_interrupted_staging(submission, monkeypatch):
    source, output = submission
    monkeypatch.setattr(dispatch, 'run_batch', lambda *a, **kw: dict(state='SUCCEEDED'))
    monkeypatch.setattr(dispatch.subprocess, 'run', lambda *a, **kw: None)
    monkeypatch.setattr(dispatch, 'collect_cloud', lambda *a: dict(batch=dict(state='SUCCEEDED')))
    dispatch.dispatch(source, output, wheel=source, wsl_distro='Ubuntu', parallel=True)
    (output/'local-input/manifest.json').unlink()
    (output/'local-input/returns.npz').unlink()
    report = dispatch.dispatch(source, output, wheel=source, wsl_distro='Ubuntu', parallel=True, resume=True)
    assert report['state'] == 'SUCCEEDED'
    assert (output/'local-input/returns.npz').read_bytes() == b'declared'


def test_resume_retries_cloud_from_original_bundle(submission, monkeypatch):
    source, output = submission
    monkeypatch.setattr(dispatch, 'run_batch', lambda *a, **kw: dict(state='SUCCEEDED'))
    monkeypatch.setattr(dispatch.subprocess, 'run', lambda *a, **kw: None)
    monkeypatch.setattr(dispatch, 'collect_cloud', lambda *a: {})
    dispatch.dispatch(source, output, wheel=source, wsl_distro='Ubuntu', parallel=True)
    job = output/'cloud-job'
    (job/'results').mkdir(parents=True)
    (job/'job.json').write_text('{}')
    (job/'results/report.json').write_text('{}')
    (job/'results/samples.npz').write_bytes(b'original')
    calls = []
    monkeypatch.setattr(dispatch.subprocess, 'run', lambda command, **kw: calls.append(command))
    def collect(path, destination):
        return dict(batch=dict(state='PARTIAL' if path == job else 'SUCCEEDED'),
                    controller=dict(released=True, budget_state='settled'))
    monkeypatch.setattr(dispatch, 'collect_cloud', collect)
    report = dispatch.dispatch(source, output, wheel=source, wsl_distro='Ubuntu', parallel=True, resume=True)
    assert report['state'] == 'SUCCEEDED'
    assert 'recover' in calls[0]
    assert '--resume-from' in calls[1]
    assert '--lifecycle-timeout' in calls[1]
    assert report['cloud']['job'] == str(job.with_name('cloud-job-resume-resume'))
    assert job.with_name('cloud-job-resume').with_suffix('.cancel').is_file()
    assert (job/'results/samples.npz').read_bytes() == b'original'


def test_collection_interruption_only_repeats_unpacking(tmp_path, monkeypatch):
    job = tmp_path/'job'
    (job/'results').mkdir(parents=True)
    (job/'results/report.json').write_text('{}')
    (job/'results/samples.npz').write_bytes(b'archive')
    destination = tmp_path/'cloud'
    staging = tmp_path/'cloud-collecting'
    staging.mkdir()
    (staging/'incomplete').write_bytes(b'partial')
    def unpack(source, target):
        target.mkdir()
        (target/'original-receipt.json').write_bytes(b'original issued receipt')
        return dict(state='SUCCEEDED')
    monkeypatch.setattr(dispatch, 'unpack_results', unpack)
    assert dispatch.collect_cloud(job, destination)['batch']['state'] == 'SUCCEEDED'
    assert (destination/'original-receipt.json').read_bytes() == b'original issued receipt'
    monkeypatch.setattr(dispatch, 'unpack_results', lambda *a: pytest.fail('repeated extraction'))
    assert dispatch.collect_cloud(job, destination)['batch']['state'] == 'SUCCEEDED'
