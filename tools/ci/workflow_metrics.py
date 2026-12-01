"""Deterministic timing analysis of GitHub Actions REST exports.

analyze(document) accepts {'samples': [{'arm': str, 'candidate': str,
'run': REST_run, 'jobs': [REST_job]}]}. Alternatively each sample has
'runs': [{'run': REST_run, 'jobs': [REST_job]}, ...] to combine workflows.
A REST jobs envelope {'jobs': [...]} is accepted; export all pages with gh.
An export may include 'timing': the REST run /timing response. For completed
runs lacking completed_at, run_started_at + run_duration_ms supplies the end.
Arm/candidate metadata, never commit SHA, defines comparison groups. Each
sample is one observation, even when it combines several workflows.

Durations are seconds. Wallclock spans earliest created_at to latest
completed_at; updated_at is never used as a finish time. Run dispatch delay is
created_at to run_started_at; runner queue is each job's created_at to started_at. Missing timestamps remain null and are exposed.
Runner totals include failed/cancelled jobs; partial sums are labeled.
Concurrency sweeps closed, half-open job intervals only and is an observed
lower bound when intervals are missing, not an account concurrency limit.
Timed jobs are ranked separately; names with a numbered shard identify shard jobs.
Shard load balance is max/mean duration across those jobs. Step categories are exclusive, matched by
name with cache before install before dependency; cache hits are not inferred.
Failure time is failed step completion when available, otherwise failed job
completion; cancelled jobs alone are not effective failures. A first observed
failure may be provisional when timings/steps are missing. Quantiles use
nearest rank ceil(p*n), omit nulls, and include sample and missing counts.
"""
import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import re


def timestamp(value):
    if value is None:
        return None
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('timestamp requires timezone')
    return parsed.timestamp()


def duration(start, end):
    if start is None or end is None:
        return None
    if end < start:
        raise ValueError('finish precedes start')
    return end - start


def quantiles(values):
    """Return nearest-rank percentiles and counts, excluding null values."""
    available = sorted(value for value in values if value is not None)
    return dict(sample_count=len(available), missing_count=len(values) - len(available),
                p50=available[math.ceil(.5 * len(available)) - 1] if available else None,
                p95=available[math.ceil(.95 * len(available)) - 1] if available else None)


def step_category(name):
    name = name.lower()
    if 'cache' in name:
        return 'cache'
    if re.search(r'\binstall\b|\bpip\b|\bnpm ci\b|\buv sync\b', name):
        return 'install'
    if re.search(r'dependenc|\bdeps\b', name):
        return 'dependency'
    return None


def concurrency(intervals):
    events = {}
    for start, end in intervals:
        if start != end:
            events[start] = events.get(start, 0) + 1
            events[end] = events.get(end, 0) - 1
    active = peak = 0
    previous = None
    histogram = {}
    for time, delta in sorted(events.items()):
        if previous is not None:
            key = str(active)
            histogram[key] = histogram.get(key, 0) + time - previous
        active += delta
        peak = max(peak, active)
        previous = time
    return dict(peak=peak, seconds_by_active_jobs=histogram)


def sample_metrics(sample):
    arm, candidate = sample['arm'], sample['candidate']
    if not isinstance(arm, str) or not isinstance(candidate, str):
        raise ValueError('arm and candidate must be explicit strings')
    exports = sample['runs'] if 'runs' in sample else [sample]
    if not exports:
        raise ValueError('sample requires at least one run')
    runs, jobs, failures, missing, intervals = [], [], [], [], []
    categories = {name: [] for name in ('cache', 'install', 'dependency')}
    jobs_complete = True
    failure_complete = True
    for i, export in enumerate(exports):
        run = export['run']
        prefix = f'runs[{i}]'
        times = [timestamp(run.get(key)) for key in
                 ('created_at', 'run_started_at', 'completed_at')]
        for key, value in zip(('created_at', 'run_started_at', 'completed_at'), times):
            if value is None:
                missing.append(f'{prefix}.run.{key}')
        created, started, ended = times
        # REST workflow runs omit completed_at. The timing endpoint supplies
        # duration measured from run_started_at, including job queues.
        timing_ms = export.get('timing', {}).get('run_duration_ms')
        if (ended is None and run.get('status') == 'completed' and
                timing_ms is not None and started is not None):
            ended = started + timing_ms / 1000
            missing.remove(f'{prefix}.run.completed_at')
        runs.append(dict(id=run.get('id'), name=run.get('name'), created=created,
                         started=started, ended=ended, conclusion=run.get('conclusion'),
                         queue_seconds=duration(created, started),
                         wallclock_seconds=duration(created, ended)))
        raw_jobs = export.get('jobs')
        if raw_jobs is None:
            missing.append(f'{prefix}.jobs')
            jobs_complete = failure_complete = False
            raw_jobs = []
        if isinstance(raw_jobs, dict):
            if raw_jobs.get('total_count', len(raw_jobs['jobs'])) != len(raw_jobs['jobs']):
                missing.append(f'{prefix}.jobs.pages')
                jobs_complete = failure_complete = False
            raw_jobs = raw_jobs['jobs']
        for j, job in enumerate(raw_jobs):
            path = f'{prefix}.jobs[{j}]'
            if job.get('conclusion') == 'skipped':
                jobs.append(dict(run_id=run.get('id'), id=job.get('id'), name=job.get('name'),
                                 conclusion='skipped', runner_seconds=None, queue_seconds=None))
                continue
            never_assigned = (job.get('conclusion') == 'cancelled' and 'runner_id' in job
                              and not job['runner_id'] and not job.get('steps'))
            start = None if job.get('status') == 'queued' or never_assigned else timestamp(job.get('started_at'))
            end = timestamp(job.get('completed_at'))
            elapsed = duration(start, end)
            for key in ('started_at', 'completed_at'):
                if job.get(key) is None:
                    missing.append(f'{path}.{key}')
            if elapsed is None:
                jobs_complete = False
            else:
                intervals.append((start, end))
            created_job = timestamp(job.get('created_at'))
            if created_job is None:
                missing.append(f'{path}.created_at')
            record = dict(run_id=run.get('id'), id=job.get('id'), name=job.get('name'),
                          conclusion=job.get('conclusion'), runner_seconds=elapsed,
                          queue_seconds=duration(created_job, start))
            jobs.append(record)
            steps = job.get('steps')
            if steps is None:
                missing.append(f'{path}.steps')
                failure_complete = False
            failed_steps = []
            for k, step in enumerate(steps or []):
                step_end = timestamp(step.get('completed_at'))
                step_time = duration(timestamp(step.get('started_at')), step_end)
                group = step_category(step.get('name', ''))
                if group:
                    categories[group].append(dict(run_id=run.get('id'), job_id=job.get('id'),
                                                  name=step.get('name'), seconds=step_time,
                                                  conclusion=step.get('conclusion')))
                    if step_time is None:
                        missing.append(f'{path}.steps[{k}].timing')
                if step.get('conclusion') in ('failure', 'timed_out'):
                    failed_steps.append(dict(source='step', run_id=run.get('id'),
                                             job_id=job.get('id'), name=step.get('name'), at=step_end))
            if failed_steps:
                failures.extend(failed_steps)
            elif job.get('conclusion') in ('failure', 'timed_out', 'startup_failure', 'action_required'):
                failures.append(dict(source='job', run_id=run.get('id'), job_id=job.get('id'),
                                     name=job.get('name'), at=end))
            if job.get('conclusion') is None:
                failure_complete = False
    origins = [run['created'] for run in runs]
    ends = [run['ended'] for run in runs]
    origin = min(origins) if None not in origins else None
    finish = max(ends) if None not in ends else None
    ranked = sorted((job for job in jobs if job['runner_seconds'] is not None),
                    key=lambda job: (-job['runner_seconds'], str(job['run_id']),
                                     str(job['id']), str(job['name'])))
    total = sum(job['runner_seconds'] for job in ranked)
    shards = [job for job in ranked
              if re.search(r'\bshard[\s-]+\d+\b', job['name'] or '', re.IGNORECASE)]
    shard_total = sum(job['runner_seconds'] for job in shards)
    known = sorted((failure for failure in failures if failure['at'] is not None),
                   key=lambda failure: (failure['at'], str(failure['run_id']),
                                        str(failure['job_id']), str(failure['name'])))
    first = dict(known[0]) if known else None
    if first:
        first['seconds_from_created'] = duration(origin, first['at'])
    observed = concurrency(intervals)
    cancellation_delays = []
    post_failure_runner_seconds = 0
    if first and first['at'] is not None:
        failure_at = first['at']
        for export in exports:
            raw = export.get('jobs') or []
            raw = raw['jobs'] if isinstance(raw, dict) else raw
            for job in raw:
                end = timestamp(job.get('completed_at'))
                if job.get('conclusion') == 'cancelled' and (end is None or end >= failure_at):
                    cancellation_delays.append(duration(failure_at, end))
        post_failure_runner_seconds = sum(max(0, end - max(start, failure_at))
                                          for start, end in intervals)
    execution_jobs = [job for job in jobs if job['conclusion'] != 'skipped']
    observed['missing_job_intervals'] = len(execution_jobs) - len(intervals)
    observed['complete'] = jobs_complete
    category_totals = {key: dict(observed_seconds=sum(s['seconds'] for s in steps
                                                    if s['seconds'] is not None),
                                 durations=quantiles([s['seconds'] for s in steps]))
                       for key, steps in categories.items()}
    return dict(arm=arm, candidate=candidate, runs=runs, jobs=jobs,
                job_counts=dict(total=len(jobs), skipped=len(jobs) - len(execution_jobs),
                                non_skipped=len(execution_jobs)),
                wallclock_seconds=duration(origin, finish),
                queue_seconds=quantiles([job['queue_seconds'] for job in execution_jobs]),
                dispatch_delay_seconds=quantiles([run['queue_seconds'] for run in runs]),
                runner_seconds=total, runner_seconds_complete=jobs_complete,
                missing_data=missing, observed_concurrency=observed,
                first_effective_failure=first,
                cancellation_after_first_failure_seconds=quantiles(cancellation_delays),
                observed_runner_seconds_after_first_failure=(post_failure_runner_seconds if first else None),
                failure_timing_complete=failure_complete and len(known) == len(failures),
                failure_observations=failures, step_categories=categories,
                step_category_totals=category_totals, slowest_jobs=ranked, slowest_shards=shards,
                load_balance_max_to_mean=shards[0]['runner_seconds'] * len(shards) / shard_total
                                         if shard_total else None)


def analyze(document):
    samples = [sample_metrics(sample) for sample in document['samples']]
    groups = {}
    for sample in samples:
        groups.setdefault((sample['arm'], sample['candidate']), []).append(sample)
    summaries = []
    for (arm, candidate), members in sorted(groups.items()):
        summaries.append(dict(arm=arm, candidate=candidate, sample_count=len(members),
                              wallclock_seconds=quantiles([s['wallclock_seconds'] for s in members]),
                              runner_seconds=quantiles([s['runner_seconds']
                                  if s['runner_seconds_complete'] else None for s in members]),
                              queue_seconds=quantiles([j['queue_seconds'] for s in members
                                                       for j in s['jobs'] if j['conclusion'] != 'skipped']),
                              dispatch_delay_seconds=quantiles([r['queue_seconds'] for s in members
                                                                for r in s['runs']])))
    return dict(schema='FACTORLAB_WORKFLOW_METRICS_V1', samples=samples, groups=summaries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = analyze(json.loads(args.input.read_text(encoding='utf-8')))
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + '\n',
                           encoding='utf-8')


if __name__ == '__main__':
    main()
