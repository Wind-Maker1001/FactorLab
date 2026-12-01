"""Measure actual lightweight V2 loader calls, without any trading gateway."""
import argparse
import cProfile
import io
import pstats
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import tempfile
from threading import Event, Thread
from time import perf_counter

from examples.external_strategy.run import EXAMPLES, example_manifest, event_for
from factorlab.prediction.stress.monitor import LatencyHistogram
from factorlab.strategies.loader import LoadedStrategy, runtime_identity
from factorlab.strategies.package import build_package, install_package
from tools.evidence.runtime_capacity import snapshot


def run(concurrency, calls):
    os.environ['FACTORLAB_STRATEGY_WORKER_POOL_MAX'] = '1'
    peaks = dict(worker_pss_kib=0, tree_pss_kib=0, tree_rss_kib=0, samples=0)
    api_durations = LatencyHistogram()
    receipts = []
    stop = Event()
    with tempfile.TemporaryDirectory(prefix='factorlab-pm04-worker-') as directory:
        root = Path(directory)
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
        manifest = example_manifest('c', commit=commit)
        archive = root / 'frozen.zip'
        build_package(EXAMPLES, manifest, archive)
        release, _ = install_package(archive, root / 'releases')
        strategies = [LoadedStrategy.from_strategy_package(release, trusted=True) for _ in range(concurrency)]
        load_receipts = [s.last_worker_receipt for s in strategies]
        event = event_for(strategies[0].spec, datetime(2026, 1, 6, 15, 30, tzinfo=timezone.utc))
        identity_profile = cProfile.Profile()
        identity_profile.runcall(runtime_identity)
        profile_text = io.StringIO()
        pstats.Stats(identity_profile, stream=profile_text).sort_stats('cumulative').print_stats(15)
        baseline = snapshot(pids=[os.getpid()])

        def sample():
            while not stop.wait(.01):
                processes = snapshot(pids=[os.getpid()])['processes']
                peaks['samples'] += 1
                peaks['worker_pss_kib'] = max(peaks['worker_pss_kib'],
                    max((p['pss_kib'] for p in processes if p['role'] == 'worker'), default=0))
                peaks['tree_pss_kib'] = max(peaks['tree_pss_kib'], sum(p['pss_kib'] for p in processes))
                peaks['tree_rss_kib'] = max(peaks['tree_rss_kib'], sum(p['rss_kib'] for p in processes))

        def invoke(strategy):
            result = []
            state = {}
            for _ in range(calls):
                called = perf_counter()
                decision = strategy.decide(event, state)
                elapsed_ns = int((perf_counter() - called) * 1e9)
                state = decision.state
                result.append((strategy.last_worker_receipt, elapsed_ns))
            return result

        thread = Thread(target=sample, daemon=True)
        thread.start()
        begin = perf_counter()
        try:
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                for group in pool.map(invoke, strategies):
                    for receipt, duration in group:
                        receipts.append(receipt)
                        api_durations.add(duration)
        finally:
            stop.set()
            thread.join()
            for strategy in strategies:
                strategy.close()
        elapsed = perf_counter() - begin
        final = snapshot(pids=[os.getpid()])
    histograms = {key: LatencyHistogram() for key in ('total', 'pre_spawn_wait_and_preparation', 'spawn', 'child_lifetime')}
    for row in receipts:
        requested, spawn, spawned, reaped, completed = (row[k] for k in (
            'requested_monotonic_ns', 'spawn_requested_monotonic_ns', 'spawned_monotonic_ns',
            'reaped_monotonic_ns', 'completed_monotonic_ns'))
        for key, duration in (('total', completed-requested), ('pre_spawn_wait_and_preparation', spawn-requested),
                              ('spawn', spawned-spawn), ('child_lifetime', reaped-spawned)):
            histograms[key].add(duration)
    return dict(schema_version=1, evidence='ISOLATED_ACTUAL_V2_LIGHTWEIGHT_FROZEN_MODEL_NOT_PREDICTION_STRATEGY',
                environment=dict(python=platform.python_version(), platform=platform.platform()),
                concurrency=concurrency, calls_per_instance=calls, host_worker_limit=1,
                elapsed_seconds=elapsed, completed_calls=len(receipts),
                cached_identity_profile=profile_text.getvalue(),
                api_decide_duration=api_durations.report(),
                durations={k: v.report() for k, v in histograms.items()}, receipts=receipts,
                load_receipts=load_receipts, baseline=baseline, final=final,
                sampled_worker_pss_peak_kib=peaks['worker_pss_kib'],
                sampled_tree_pss_peak_kib=peaks['tree_pss_kib'],
                sampled_tree_rss_peak_kib=peaks['tree_rss_kib'],
                sample_count=peaks['samples'], sampled_peak_scope='10ms existing snapshot collector; constant-memory peak aggregation; lower bound, not high-water PSS',
                peak_child_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                child_rss_scope='largest individual reaped child including source-version git; not Worker-specific, a sum, or simultaneous peak')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--concurrency', type=int, default=4)
    parser.add_argument('--calls', type=int, default=8)
    args = parser.parse_args()
    if args.concurrency < 1 or args.calls < 1:
        parser.error('positive concurrency and calls required')
    result = run(args.concurrency, args.calls)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
    print(json.dumps(dict(output=str(args.output), durations=result['durations'],
                          child_rss_peak_kib=result['peak_child_rss_kib'])))


if __name__ == '__main__':
    main()
