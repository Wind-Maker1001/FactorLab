"""Read-only evidence from one offline_soak workload-1 directory."""
import argparse
from heapq import heappush, heapreplace
import json
import math
from pathlib import Path


MARKETS = ('stock', 'perp')


def summarize(root):
    root = Path(root)
    env = json.loads((root/'environment.json').read_text(encoding='utf8'))
    slots, every = env['slots'], env['recover_every']
    if env['workload'] != 1 or slots < 1 or every < 1 or env['interval'] <= 0:
        raise ValueError('expected offline_soak workload 1')
    count = missed = overruns = checks = 0
    peak = late = 0.
    last = -1
    fills = dict.fromkeys(MARKETS, 0)
    failures = dict.fromkeys(MARKETS, 0)
    tail = []
    capacity = slots//100 + 1
    pending = None
    truncated = False
    with (root/'samples.jsonl').open('rb') as stream:
        for line in stream:
            if not line.endswith(b'\n'):
                truncated = True
                break
            row = json.loads(line)
            if row['kind'] == 'recovery':
                if pending is not None:
                    raise ValueError('duplicate recovery')
                pending = row['time']
                checks += 1
                for market in MARKETS:
                    failures[market] += row['consistent'][market] is not True
                continue
            if row['kind'] != 'sample':
                raise ValueError('unknown log record')
            index = row['index']
            if (type(index) is not int or not last < index < slots or row['missed'] != index-last-1
                    or row['time'] != env['synthetic_start'] + index*env['synthetic_step']):
                raise ValueError('inconsistent slot sequence')
            count += 1
            if pending != (row['time'] if count % every == 0 else None):
                raise ValueError('periodic recovery does not match sample')
            pending = None
            last = index
            missed += row['missed']
            for market in MARKETS:
                fills[market] += row['markets'][market]['fills']
            duration = row['seconds'] + row['lateness']
            if not math.isfinite(duration) or row['seconds'] < 0:
                raise ValueError('invalid timing')
            peak = max(peak, row['seconds'])
            late = max(late, row['lateness'])
            overruns += duration > env['interval']
            if len(tail) < capacity:
                heappush(tail, duration)
            elif duration > tail[0]:
                heapreplace(tail, duration)

    remaining = slots-last-1
    summary = root/'summary.json'
    final = None
    if summary.exists():
        try:
            final = json.loads(summary.read_text(encoding='utf8'))
        except json.JSONDecodeError:
            truncated = True
    complete = final is not None
    if complete:
        expected = dict(executed=count, missed=missed+remaining, overruns=overruns, fills=fills,
                        max_seconds=peak, max_lateness=late, recoveries=checks)
        terminal = env['synthetic_start']+last*env['synthetic_step'] if count % every else None
        if (truncated or pending != terminal or any(failures.values())
                or any(final[key] != value for key, value in expected.items())):
            raise ValueError('completion summary contradicts log')
        missed += remaining
    return dict(scope='offline synthetic dual-market workload', environment=env,
                status='complete' if complete else 'fragment', truncated=truncated,
                elapsed_seconds=final['elapsed'] if complete else None,
                scheduled=slots, executed=count, missed=missed, unobserved=0 if complete else remaining,
                fills=fills, overruns=overruns, max_seconds=peak, max_lateness=late,
                scheduled_to_completion_p99_seconds=sorted(tail, reverse=True)[count//100] if count else None,
                recoveries=checks, recovery_failures=failures,
                recovery_consistent=not any(failures.values()) if checks else None)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    print(json.dumps(summarize(parser.parse_args().root), indent=2, allow_nan=False))
