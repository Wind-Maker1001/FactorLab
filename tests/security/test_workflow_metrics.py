"""REST timing fixtures, including unfinished and failed observations."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest


TOOL = Path(__file__).resolve().parents[2] / 'tools/ci/workflow_metrics.py'
spec = importlib.util.spec_from_file_location('workflow_metrics', TOOL)
metrics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(metrics)


def time(seconds):
    if seconds is None:
        return None
    return f'2026-01-01T00:{seconds // 60:02d}:{seconds % 60:02d}Z'


def job(identifier, start, end, conclusion='success', steps=None):
    return dict(id=identifier, name=f'shard-{identifier}', created_at=time(start - 10), started_at=time(start),
                completed_at=time(end), conclusion=conclusion,
                steps=[] if steps is None else steps)


def sample(jobs, end=50, arm='baseline', candidate='candidate-a'):
    return dict(arm=arm, candidate=candidate,
                run=dict(id=1, head_sha='same-sha', created_at=time(0),
                         run_started_at=time(10), completed_at=time(end)), jobs=jobs)


def step(name, start, end, conclusion='success'):
    return dict(name=name, started_at=time(start), completed_at=time(end), conclusion=conclusion)


def test_queue_wallclock_overlap_and_failed_cancelled_runner_cost():
    result = metrics.sample_metrics(sample([
        job(1, 10, 30, 'failure'), job(2, 20, 50, 'cancelled'), job(3, 30, 40)]))
    assert result['wallclock_seconds'] == 50
    assert result['queue_seconds'] == dict(sample_count=3, missing_count=0, p50=10, p95=10)
    assert result['dispatch_delay_seconds'] == dict(sample_count=1, missing_count=0, p50=10, p95=10)
    assert result['runner_seconds'] == 60
    assert result['runner_seconds_complete']
    assert result['observed_concurrency'] == dict(
        peak=2, seconds_by_active_jobs={'1': 20, '2': 20},
        missing_job_intervals=0, complete=True)
    assert [j['id'] for j in result['slowest_shards']] == [2, 1, 3]
    assert result['load_balance_max_to_mean'] == 1.5


def test_shard_balance_excludes_coverage_aggregation_and_keeps_runner_cost():
    execution = job(1, 10, 30)
    execution['name'] = 'Required current / Extended software Python 3.13 shard 0'
    coverage = job(2, 30, 90)
    coverage['name'] = 'Verify actual three-shard coverage'
    pr_coverage = job(3, 30, 80)
    pr_coverage['name'] = 'Verify PR actual sharded coverage'
    result = metrics.sample_metrics(sample([execution, coverage, pr_coverage], end=90))
    assert [entry['id'] for entry in result['slowest_shards']] == [1]
    assert result['load_balance_max_to_mean'] == 1
    assert result['runner_seconds'] == 130


@pytest.mark.parametrize('has_timestamps', [True, False])
def test_skipped_scheduler_entries_are_not_runner_queue_samples(has_timestamps):
    skipped = job(2, 20, 20, 'skipped')
    if not has_timestamps:
        skipped['started_at'] = skipped['completed_at'] = None
    fixture = sample([job(1, 10, 30), skipped])
    report = metrics.analyze({'samples': [fixture]})
    result = report['samples'][0]
    assert result['job_counts'] == dict(total=2, skipped=1, non_skipped=1)
    assert result['queue_seconds'] == dict(sample_count=1, missing_count=0, p50=10, p95=10)
    assert report['groups'][0]['queue_seconds'] == result['queue_seconds']
    assert result['runner_seconds'] == 20 and result['runner_seconds_complete']
    assert result['observed_concurrency']['missing_job_intervals'] == 0
    assert result['failure_timing_complete']
    assert [item['id'] for item in result['slowest_jobs']] == [1]
    assert result['missing_data'] == []


def test_queued_job_placeholder_start_is_not_an_observed_runner_start():
    queued = job(2, 20, None, None)
    queued.update(status='queued', runner_id=0)
    result = metrics.sample_metrics(sample([job(1, 10, 30), queued], end=None))
    assert result['jobs'][1]['queue_seconds'] is None
    assert result['queue_seconds'] == dict(sample_count=1, missing_count=1, p50=10, p95=10)
    assert not result['runner_seconds_complete']


def test_cancelled_unassigned_job_does_not_have_runner_execution():
    cancelled = job(2, 20, 19, 'cancelled')
    cancelled.update(status='completed', runner_id=None)
    result = metrics.sample_metrics(sample([job(1, 10, 30), cancelled]))
    assert result['jobs'][1]['runner_seconds'] is None
    assert result['jobs'][1]['queue_seconds'] is None
    assert not result['runner_seconds_complete']
    assert result['runner_seconds'] == 20


def test_partial_does_not_use_updated_at_or_invent_job_finish():
    fixture = sample([job(1, 10, 20), job(2, 15, None, None)], end=None)
    fixture['run']['updated_at'] = time(59)
    result = metrics.analyze({'samples': [fixture]})
    observed = result['samples'][0]
    assert observed['wallclock_seconds'] is None
    assert observed['runner_seconds'] == 10
    assert not observed['runner_seconds_complete']
    assert not observed['failure_timing_complete']
    assert observed['observed_concurrency']['peak'] == 1
    assert observed['observed_concurrency']['missing_job_intervals'] == 1
    assert observed['missing_data'] == ['runs[0].run.completed_at', 'runs[0].jobs[1].completed_at']
    assert result['groups'][0]['wallclock_seconds']['sample_count'] == 0
    assert result['groups'][0]['runner_seconds']['missing_count'] == 1


def test_first_failure_uses_step_not_cleanup_finish_and_retains_unknown():
    fixture = sample([
        job(1, 10, 50, 'failure', [step('test', 11, 18, 'failure'), step('cleanup', 18, 50)]),
        job(2, 10, 25, 'failure', [step('test', 11, 23, 'failure')]),
        job(3, 10, None, 'failure', [step('unknown failure', 11, None, 'failure')]),
        job(4, 10, 15, 'cancelled')])
    result = metrics.sample_metrics(fixture)
    assert result['first_effective_failure']['at'] == metrics.timestamp(time(18))
    assert result['first_effective_failure']['source'] == 'step'
    assert result['first_effective_failure']['seconds_from_created'] == 18
    assert len(result['failure_observations']) == 3
    assert not result['failure_timing_complete']


def test_failure_tail_includes_cleanup_and_cancellation_but_not_earlier_cancels():
    fixture = sample([
        job(1, 10, 30, 'failure', [step('test', 11, 20, 'failure')]),
        job(2, 15, 40, 'cancelled'),
        job(3, 25, 35),
        job(4, 10, 15, 'cancelled'),
        job(5, 30, None, 'cancelled'),
    ])
    result = metrics.sample_metrics(fixture)
    assert result['cancellation_after_first_failure_seconds'] == dict(
        sample_count=1, missing_count=1, p50=20, p95=20)
    assert result['observed_runner_seconds_after_first_failure'] == 40
    assert not result['runner_seconds_complete']
    successful = metrics.sample_metrics(sample([job(1, 10, 30)]))
    assert successful['observed_runner_seconds_after_first_failure'] is None
    assert successful['cancellation_after_first_failure_seconds']['sample_count'] == 0


def test_job_failure_fallback_and_missing_steps():
    failed = job(1, 10, 30, 'failure')
    del failed['steps']
    result = metrics.sample_metrics(sample([failed]))
    assert result['first_effective_failure']['source'] == 'job'
    assert not result['failure_timing_complete']
    assert result['runner_seconds_complete']
    assert 'runs[0].jobs[0].steps' in result['missing_data']


def test_step_categories_are_exclusive_and_missing_timings_visible():
    result = metrics.sample_metrics(sample([job(1, 10, 50, steps=[
        step('Restore dependency cache', 10, 13), step('Install dependencies', 13, 23),
        step('Resolve dependencies', 23, 28), step('Save cache', 28, None),
        step('Run tests', 28, 40)])]))
    totals = result['step_category_totals']
    assert totals['cache']['observed_seconds'] == 3
    assert totals['cache']['durations']['missing_count'] == 1
    assert totals['install']['observed_seconds'] == 10
    assert totals['dependency']['observed_seconds'] == 5
    assert 'runs[0].jobs[0].steps[3].timing' in result['missing_data']


def test_nearest_rank_quantiles_and_empty_samples():
    assert metrics.quantiles(list(range(1, 21)) + [None]) == dict(
        sample_count=20, missing_count=1, p50=10, p95=19)
    assert metrics.quantiles([1, 100])['p50'] == 1
    assert metrics.quantiles([]) == dict(sample_count=0, missing_count=0, p50=None, p95=None)


def test_multi_workflow_candidate_and_explicit_groups_not_sha():
    first = sample([job(1, 10, 30)])
    second = sample([job(2, 20, 50)], end=60)
    second['run']['id'] = 2
    combined = dict(arm='baseline', candidate='a', runs=[first, second])
    result = metrics.analyze({'samples': [combined, sample([], candidate='b'),
                                          sample([], arm='proposed', candidate='a')]})
    assert len(result['groups']) == 3
    observed = result['samples'][0]
    assert observed['wallclock_seconds'] == 60
    assert observed['runner_seconds'] == 50
    assert observed['observed_concurrency']['peak'] == 2
    assert result['groups'][0]['sample_count'] == 1


def test_missing_jobs_and_unexported_pages_are_explicit():
    fixture = sample([])
    del fixture['jobs']
    result = metrics.sample_metrics(fixture)
    assert not result['runner_seconds_complete']
    assert 'runs[0].jobs' in result['missing_data']
    fixture['jobs'] = dict(total_count=2, jobs=[job(1, 10, 20)])
    result = metrics.sample_metrics(fixture)
    assert not result['observed_concurrency']['complete']
    assert 'runs[0].jobs.pages' in result['missing_data']


def test_touching_and_zero_duration_intervals_do_not_overlap():
    assert metrics.concurrency([(0, 10), (10, 20), (5, 5)]) == dict(
        peak=1, seconds_by_active_jobs={'1': 20})


def test_invalid_interval_fails_fast():
    with pytest.raises(ValueError, match='finish precedes start'):
        metrics.sample_metrics(sample([job(1, 30, 20)]))


def test_rest_timing_endpoint_and_job_queue_are_not_dispatch_delay():
    fixture = sample([job(1, 30, 50)], end=None)
    fixture['run']['status'] = 'completed'
    fixture['timing'] = dict(run_duration_ms=40000)
    fixture['jobs'][0]['created_at'] = time(10)
    result = metrics.sample_metrics(fixture)
    assert result['wallclock_seconds'] == 50
    assert result['queue_seconds']['p50'] == 20
    assert result['dispatch_delay_seconds']['p50'] == 10
    assert 'runs[0].run.completed_at' not in result['missing_data']
    fixture['run']['status'] = 'in_progress'
    assert metrics.sample_metrics(fixture)['wallclock_seconds'] is None


def test_cli_json_roundtrip_is_deterministic(tmp_path):
    source, output = tmp_path / 'input.json', tmp_path / 'output.json'
    document = {'samples': [sample([job(1, 10, 30)])]}
    source.write_text(json.dumps(document), encoding='utf-8')
    subprocess.run([sys.executable, '-I', str(TOOL), '--input', str(source),
                    '--output', str(output)], check=True)
    assert output.read_text(encoding='utf-8') == json.dumps(
        metrics.analyze(document), indent=2, sort_keys=True, allow_nan=False) + '\n'
