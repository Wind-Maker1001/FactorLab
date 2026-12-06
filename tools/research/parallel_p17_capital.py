"""Run unstarted capital accounts in bounded, isolated subprocesses."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import product
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from threading import Event, Thread

import psutil

CAPITALS = (300000, 50000, 20000, 10000, 5000, 1000)
VARIANTS = ('expanded_equal', 'expanded_dynamic')
PRECISIONS = ('integer', 'fractional-long')


def remaining_accounts(root):
    """Existing directories belong to completed or active serial accounts."""
    return [(variant, capital, precision) for variant, capital, precision
            in product(VARIANTS, CAPITALS, PRECISIONS)
            if not (root / f'{variant}-{capital}-{precision}').exists()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-root', type=Path, required=True)
    parser.add_argument('--screen', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--features', action='store_true')
    parser.add_argument('--reserve-only', action='store_true')
    args = parser.parse_args()
    reservation = args.work / 'reserved-accounts.json'
    if args.reserve_only:
        args.work.mkdir(exist_ok=False, parents=True)
        jobs = remaining_accounts(args.screen)
        # Exclusive directories stop the serial runner at the next account,
        # after its currently active account has committed its result.
        for variant, capital, precision in jobs:
            (args.screen / f'{variant}-{capital}-{precision}').mkdir()
        reservation.write_text(json.dumps(jobs, indent=2) + '\n')
        print(json.dumps(dict(reserved=len(jobs))), flush=True)
        return
    jobs = [job for job in json.loads(reservation.read_text())
            if not (args.screen / ('-'.join(map(str, job))) / 'result.json').exists()
            and not (args.work / '-'.join(map(str, job))).exists()]
    parser_workers = 8 if any(args.work.glob('*.log')) else 4
    runner = Path(__file__).with_name('replay_p17_capital_precision.py')
    env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1',
               MKL_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1')

    def run(job):
        variant, capital, precision = job
        name = f'{variant}-{capital}-{precision}'
        output = args.work / name
        command = [sys.executable, '-I', str(runner), '--private-root', str(args.private_root),
                   '--window', 'development', '--sessions', '70', '--variants', variant,
                   '--capitals', str(capital), '--precision', precision, '--output', str(output)]
        if args.features:
            command.append('--features')
        started = time.perf_counter()
        with (args.work / (name + '.log')).open('w', encoding='utf-8') as log:
            completed = subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT)
        if completed.returncode:
            failure = dict(account=name, status='FAILED_REQUIRES_INVESTIGATION',
                           returncode=completed.returncode, seconds=time.perf_counter() - started,
                           sessions=0)
            (output / 'failure.json').write_text(json.dumps(failure, indent=2) + '\n')
            return failure
        account = output / name
        result = json.loads((account / 'result.json').read_text())
        target = args.screen / name
        target.rmdir()
        account.rename(target)
        return dict(account=name, seconds=time.perf_counter() - started,
                    sessions=result['sessions'])

    measurements = []
    while jobs:
        workers = (parser_workers if not measurements else 8 if len(measurements) == 1 else
                   max(measurements, key=lambda row: row['sessions_per_second'])['workers'])
        batch, jobs = jobs[:workers], jobs[workers:]
        started = time.perf_counter()
        stop = Event()
        samples = []

        def measure():
            process = psutil.Process()
            while not stop.wait(2):
                children = process.children(recursive=True)
                rss = 0
                for child in children:
                    try:
                        rss += child.memory_info().rss
                    except psutil.NoSuchProcess:
                        pass  # A completed account can exit during a resource sample.
                samples.append(dict(elapsed=time.perf_counter() - started,
                    cpu_percent=psutil.cpu_percent(), available_bytes=psutil.virtual_memory().available,
                    process_tree_rss=rss, processes=len(children)))
        sampler = Thread(target=measure)
        sampler.start()
        try:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = [future.result() for future in as_completed([pool.submit(run, job) for job in batch])]
        finally:
            stop.set()
            sampler.join()
        elapsed = time.perf_counter() - started
        (args.work / f'resources-{len(measurements)}.json').write_text(json.dumps(samples) + '\n')
        measurement = dict(workers=workers, accounts=len(batch), wall_seconds=elapsed,
                           sessions_per_second=sum(row['sessions'] for row in results) / elapsed,
                           results=results)
        measurements.append(measurement)
        (args.work / 'throughput.json').write_text(json.dumps(measurements, indent=2) + '\n')
        print(json.dumps(measurement), flush=True)
    accounts = [json.loads(path.read_text()) for path in args.screen.glob('*/result.json')]
    (args.work / 'accounts.json').write_text(json.dumps(accounts, indent=2) + '\n')


if __name__ == '__main__':
    main()
