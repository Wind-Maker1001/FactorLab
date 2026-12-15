"""Read-only evidence from one offline_soak workload directory."""
import argparse
from heapq import heappush, heapreplace
import json
import math
from pathlib import Path


MARKETS = ('stock', 'perp')


def _retain(tail, slots, duration):
    if len(tail) <= slots//100:
        heappush(tail, duration)
    elif duration > tail[0]:
        heapreplace(tail, duration)


def _p99(tail, count):
    return sorted(tail, reverse=True)[count//100] if count else None


def summarize(root):
    root = Path(root)
    env = json.loads((root/'environment.json').read_text(encoding='utf8'))
    if env['workload'] == 2:
        final = root/'summary.json'
        result = _host_summary(root, env, final.exists())
        if final.exists() and json.loads(final.read_text(encoding='utf8')) != result:
            raise ValueError('completion summary contradicts Host evidence')
        return result
    slots, every = env['slots'], env['recover_every']
    if env['workload'] != 1 or slots < 1 or every < 1 or env['interval'] <= 0:
        raise ValueError('expected offline_soak workload 1')
    count = missed = overruns = checks = 0
    peak = late = 0.
    last = -1
    fills = dict.fromkeys(MARKETS, 0)
    failures = dict.fromkeys(MARKETS, 0)
    tail = []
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
            _retain(tail, slots, duration)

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
                scheduled_to_completion_p99_seconds=_p99(tail, count),
                recoveries=checks, recovery_failures=failures,
                recovery_consistent=not any(failures.values()) if checks else None)


def _host_summary(root, env, complete):
    slots = env['slots']
    last = -1
    n = checks = overruns = 0
    failures = dict.fromkeys(MARKETS,0)
    markets = {a:dict(scheduled=len(range(0,slots,s)),actual=0,already_committed=0,paused=0)
               for a,s in env['stride'].items()}
    tail, segments = [], []
    truncated = False
    verified = None
    latest = dict.fromkeys(MARKETS, -1)
    pending = dict.fromkeys(MARKETS, 0)
    timed = 0
    with (root/'samples.jsonl').open('rb') as stream:
        for line in stream:
            if not line.endswith(b'\n'):
                truncated = True
                break
            row = json.loads(line)
            if row['kind'] == 'start':
                if row['offset'] != last+1:
                    raise ValueError('inconsistent Host restart offset')
                for asset, fact in row.get('committed', {}).items():
                    index, remainder = divmod(fact['time']-env['synthetic_start'], env['synthetic_step'])
                    if (remainder or not last < index < slots or index % env['stride'][asset]
                            or index < latest[asset]):
                        raise ValueError('invalid recovered decision cursor')
                    if index != latest[asset]:
                        latest[asset] = index
                        pending[asset] += 1
                        markets[asset]['actual'] += 1
                        markets[asset]['already_committed'] += 1
                        markets[asset]['paused'] += int(fact['paused'])
                segments.append(row)
                continue
            if row['kind'] == 'recovery':
                checks += 1
                verified = row['count']
                for asset in MARKETS:
                    failures[asset] += row['consistent'][asset] is not True
                continue
            index = row['index']
            if (row['kind'] != 'sample' or not last < index < slots or row['missed'] != index-last-1
                    or row['time'] != env['synthetic_start'] + index*env['synthetic_step']):
                raise ValueError('inconsistent Host slot')
            due = {a for a,s in env['stride'].items() if index%s == 0}
            if row['markets'].keys() != due:
                raise ValueError('inconsistent market schedule')
            replayed = False
            for asset in MARKETS:
                if latest[asset] > index:
                    raise ValueError('dispatch before recovered cursor')
                pending[asset] = 0
            for asset, info in row['markets'].items():
                decided = info['status'] in ('decided','already_committed')
                if decided and info['decision_time'] != row['time']:
                    raise ValueError('missing durable Host decision')
                m = markets[asset]
                replayed |= info['status'] == 'already_committed'
                if latest[asset] == index:
                    if info['status'] != 'already_committed':
                        raise ValueError('recovered decision was dispatched again')
                    continue
                m['actual'] += decided
                m['already_committed'] += info['status'] == 'already_committed'
                m['paused'] += bool(info['paused']) and decided
            last = index
            n += 1
            if n%env['recover_every'] == 0 and verified != n:
                raise ValueError('missing periodic Host recovery')
            if replayed:
                continue
            timed += 1
            elapsed = row['lateness']+row['seconds']
            overruns += elapsed > env['interval']
            _retain(tail, slots, elapsed)
    if complete and (truncated or any(failures.values()) or verified != n or not segments):
        raise ValueError('incomplete Host verification')
    covered = slots if complete else last+1
    for asset,m in markets.items():
        seen = len(range(0,covered,env['stride'][asset]))
        # In a fragment, observed commits beyond the last sample are known,
        # but the remaining due slots are not yet established misses.
        if not complete:
            seen += pending[asset]
        m.update(missed=seen-m['actual'], unobserved=m['scheduled']-seen)
    return dict(scope='offline synthetic Host/Portfolio/dispatch',environment=env,segments=segments,
                status='complete' if complete else 'fragment',executed=n,scheduled=slots,
                missed=covered-n,unobserved=slots-covered,markets=markets,truncated=truncated,
                overruns=overruns,recoveries=checks,recovery_failures=failures,
                recovery_consistent=not any(failures.values()) if checks else None,
                timed_samples=timed, scheduled_to_completion_p99_seconds=_p99(tail, timed))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    print(json.dumps(summarize(parser.parse_args().root), indent=2, allow_nan=False))
