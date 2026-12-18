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


def _resource_rows(root, segment, result):
    """One process segment; 100 percent denotes one fully occupied CPU core."""
    result.update(segment=segment, status='fragment', records=0, truncated=False)
    try:
        stream = (root/f'resources-{segment}.jsonl').open('rb')
    except FileNotFoundError:
        result['missing'] = True
        return
    first = last = None
    peak = high = 0
    storage_peak = {}
    recoveries = 0
    with stream:
        for line in stream:
            if not line.endswith(b'\n'):
                result['truncated'] = True
                break
            row = json.loads(line)
            if row['segment'] != segment:
                raise ValueError('wrong resource segment')
            if first is None:
                if row['phase'] != 'start':
                    raise ValueError('missing resource start')
                first = row
            elif (row['pid'] != first['pid'] or last['phase'] == 'end'
                  or row['phase'] not in ('sample', 'before_recovery', 'end')
                  or row['elapsed_seconds'] < last['elapsed_seconds']
                  or row['process_cpu_seconds'] < last['process_cpu_seconds']):
                raise ValueError('inconsistent resource segment')
            peak = max(peak, row['rss_bytes'])
            high = max(high, row['process_peak_rss_bytes'])
            if 'resources_log_bytes' in first:
                for key in ('sqlite_main_bytes', 'sqlite_wal_bytes', 'sqlite_shm_bytes', 'sqlite_bytes',
                            'samples_log_bytes', 'resources_log_bytes', 'observed_storage_bytes'):
                    storage_peak[key] = max(storage_peak.get(key, 0), row[key])
            if 'backup_bytes' in row:
                storage_peak['backup_bytes'] = max(storage_peak.get('backup_bytes', 0), row['backup_bytes'])
            if row['phase'] == 'before_recovery':
                recoveries += 1
            else:
                result['records'] += 1
            last = row
            last_bytes = len(line)
            if row['phase'] == 'start':
                yield 'start', 'resources_log_bytes' in row
            elif row['phase'] != 'end':
                yield row['phase'], row['index']
    if not first:
        return result
    span = last['elapsed_seconds'] - first['elapsed_seconds']
    cpu = last['process_cpu_seconds'] - first['process_cpu_seconds']
    if last['phase'] == 'end' and not result['truncated']:
        result['status'] = 'complete'
    result.update(pid=first['pid'], observed_seconds=span, process_cpu_seconds=cpu,
                  average_cpu_percent_one_core=100*cpu/span if span else None,
                  sampled_peak_rss_bytes=peak, process_peak_rss_bytes=high)
    for key in ('rss_bytes', 'sqlite_main_bytes', 'sqlite_wal_bytes', 'sqlite_shm_bytes',
                'sqlite_bytes', 'samples_log_bytes'):
        result[key] = dict(first=first[key], last=last[key], change=last[key]-first[key])
    if storage_peak:
        result.update(before_recovery_records=recoveries, observed_peak_bytes=storage_peak)
        for key in ('resources_log_bytes', 'observed_storage_bytes'):
            result[key] = dict(first=first[key], last=last[key], change=last[key]-first[key])
        if 'after_close' in last and result['status'] == 'complete':
            closed = last['after_close'].copy()
            # The line length includes the platform-specific newline, and no later segment.
            closed['resources_log_bytes'] += last_bytes
            closed['observed_storage_bytes'] += last_bytes
            result['after_close'] = closed
    return result


class _Coverage:
    """Compare both streams in lockstep, keeping only the current resource segment."""
    def __init__(self, root, cadence):
        self.root = root
        self.cadence = cadence
        self.results = []
        self.rows = None

    def start(self):
        self.finish()
        result = {}
        self.rows = _resource_rows(self.root, len(self.results), result)
        self.results.append(result)
        _, self.modern = next(self.rows, (None, False))
        self.samples = self.checks = 0
        self.mismatch = False
        self.last = None
        self.pending = False

    def expect(self, phase, index):
        if phase == 'before_recovery':
            if not self.modern:
                return
            self.checks += 1
        else:
            self.samples += 1
        if next(self.rows, None) != (phase, index):
            self.mismatch = True

    def recovery(self, count, observed):
        # Periodic verification is logged before its sample, final verification after.
        if count == observed:
            self.expect('before_recovery', self.last)
        else:
            self.pending = True

    def sample(self, count, index):
        if self.pending:
            self.expect('before_recovery', index)
            self.pending = False
        if count % self.cadence == 0:
            self.expect('sample', index)
        self.last = index

    def finish(self):
        if self.rows is None:
            return
        for _ in self.rows:
            self.mismatch = True
        result = self.results[-1]
        if not result['records']:
            return
        actual = result['records'] - 1 - int(result['status'] == 'complete')
        if self.samples > actual:
            result['missing_samples'] = self.samples - actual
        if self.checks > result.get('before_recovery_records', 0):
            result['missing_before_recovery'] = self.checks - result.get('before_recovery_records', 0)
        if self.pending or self.mismatch:
            result.update(status='fragment', coverage_mismatch=True)
            result.pop('after_close', None)


def summarize(root, *, cursors=None):
    root = Path(root)
    env = json.loads((root/'environment.json').read_text(encoding='utf8'))
    if env['workload'] == 2:
        final = root/'summary.json'
        complete = final.exists()
        coverage = _Coverage(root, env['resource_every']) if env.get('resource_every') else None
        try:
            result = _host_summary(root, env, complete, coverage=coverage, cursors=cursors)
            if coverage:
                coverage.finish()
        finally:
            if coverage and coverage.rows is not None:
                coverage.rows.close()
        if complete and (saved := json.loads(final.read_text(encoding='utf8'))) != result:
            def historical(report):
                if 'history_prefix' not in saved and all(v == 'unverified' for v in report['history_prefix'].values()):
                    report = {k:v for k,v in report.items() if k != 'history_prefix'}
                if 'history_identity' not in saved and not any(
                        'simulation_id' in item for item in report['history_identity'].values()):
                    return {k:v for k,v in report.items() if k != 'history_identity'}
                return report
            if saved != historical(result) and saved != historical(_host_summary(root, env, True, legacy=True)):
                raise ValueError('completion summary contradicts Host evidence')
        if coverage:
            result['resource_segments'] = coverage.results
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


def _last_obligations(market, detail, stamp, status, identity):
    if detail is None or 'obligations' not in detail:
        market.pop('last_obligations', None)
        return
    last = market['last_obligations'] = dict(detail['obligations'], time=stamp,
                                              cursor=detail['cursor'], tail=detail['tail'])
    if identity:
        last['simulation_id'] = identity
    if 'observation' in detail:
        last.update(detail['observation'], status=status, control=detail['control'])


def _host_summary(root, env, complete, *, legacy=False, coverage=None, cursors=None):
    slots = env['slots']
    base = env.get('observation_start', 0)
    last = base-1

    def check_cursor(asset, stamp):
        if cursors is not None and stamp > cursors[asset]:
            raise ValueError(f'{asset} observation ahead of durable decision')
    n = checks = overruns = 0
    failures = dict.fromkeys(MARKETS,0)
    markets = {a:dict(scheduled=len(range(0,slots,s))-len(range(0,base,s)),actual=0,already_committed=0,paused=0)
               for a,s in env['stride'].items()}
    tail, segments = [], []
    truncated = False
    verified = None
    prefix_seen = set()
    prefix_missing = set()
    identities = {}
    unbound = set()

    def bind(asset, identity):
        if not identity:
            unbound.add(asset)
        elif identities.setdefault(asset, identity) != identity:
            raise ValueError(f'{asset} simulation identity mismatch')

    latest = dict.fromkeys(MARKETS, -1)
    pending = dict.fromkeys(MARKETS, 0)
    reasons = {asset: {} for asset in MARKETS}
    incomplete = dict.fromkeys(MARKETS, 0)
    outstanding = []
    backups = dict(saved=0, failed=0, uncommitted=0, seconds=0, bytes=0)
    timed = 0
    with (root/'samples.jsonl').open('rb') as stream:
        for line in stream:
            if not line.endswith(b'\n'):
                truncated = True
                break
            row = json.loads(line)
            prefix_seen.update(row.get('prefixes', {}))
            prefix_missing.update(a for a in MARKETS if a not in row.get('prefixes', {}))
            if row['kind'] in ('start', 'recovery'):
                for asset in MARKETS:
                    bind(asset, row.get('simulation_ids', {}).get(asset))
            if row['kind'] == 'start':
                if row['offset'] != last+1:
                    raise ValueError('inconsistent Host restart offset')
                for asset, fact in row.get('committed', {}).items():
                    check_cursor(asset, fact['time'])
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
                if coverage:
                    coverage.start()
                segments.append(row)
                continue
            if row['kind'] == 'recovery':
                checks += 1
                verified = row['count']
                if coverage:
                    coverage.recovery(verified, n)
                outstanding = row.get('report_gaps', [])
                for asset in MARKETS:
                    if 'accounts' in row:
                        _last_obligations(markets[asset], row['accounts'].get(asset), row['observation_time'],
                                          'recovery', row.get('simulation_ids', {}).get(asset))
                        if 'observed_utc' in row and 'last_obligations' in markets[asset]:
                            markets[asset]['last_obligations']['observed_utc'] = row['observed_utc']
                    if asset in outstanding and row['consistent'][asset] is None:
                        incomplete[asset] += 1
                    else:
                        failures[asset] += row['consistent'][asset] is not True
                continue
            index = row['index']
            if (row['kind'] != 'sample' or not last < index < slots or row['missed'] != index-last-1
                    or row['time'] != env['synthetic_start'] + index*env['synthetic_step']):
                raise ValueError('inconsistent Host slot')
            due = {a for a,s in env['stride'].items() if index%s == 0}
            if row['markets'].keys() != due:
                raise ValueError('inconsistent market schedule')
            if 'backup' in row:
                backup = row['backup']
                backups[backup['status']] += 1
                if 'verification_seconds' in backup:
                    backups['verification_seconds'] = backups.get('verification_seconds', 0) + backup['verification_seconds']
                    if backup['status'] == 'saved':
                        backups['reused'] = backups.get('reused', 0) + 1
                else:
                    backups['seconds'] += backup['seconds']
                backups['bytes'] += backup.get('bytes', 0)
            replayed = False
            for asset in MARKETS:
                if latest[asset] > index:
                    raise ValueError('dispatch before recovered cursor')
                pending[asset] = 0
            for asset, info in row['markets'].items():
                bind(asset, info.get('simulation_id'))
                check_cursor(asset, info['decision_time'])
                status = info['status']
                if legacy and status in ('stopped', 'halted'):
                    raise ValueError('legacy summary cannot represent account controls')
                decided = status in ('decided', 'already_committed')
                if decided and info['decision_time'] != row['time']:
                    raise ValueError('missing durable Host decision')
                m = markets[asset]
                if info.get('report_gap') or status == 'report_gap':
                    m['report_gaps'] = m.get('report_gaps', 0) + 1
                    if status == 'report_gap' and info['decision_time'] == row['time']:
                        decided = True
                    # Periodic verification precedes the matching sample in the log.
                    if verified != n + 1 and asset not in outstanding:
                        outstanding.append(asset)
                if not legacy and status == 'unknown' and info['decision_time'] == row['time']:
                    # This is an attribute of a decision, including a recovered one.
                    m['unknown_committed'] = m.get('unknown_committed', 0) + 1
                    decided = True
                replayed |= status == 'already_committed'
                detail = info.get('dispatch')
                if detail is not None:
                    bind(asset, detail.get('simulation_id'))
                if detail is not None:
                    _last_obligations(m, detail, row['time'], status, detail.get('simulation_id'))
                else:
                    _last_obligations(m, info.get('account'), row['time'], status, info.get('simulation_id'))
                if latest[asset] == index:
                    if status != 'already_committed':
                        if legacy or status == 'decided' or info['decision_time'] != row['time']:
                            raise ValueError('recovered decision was dispatched again')
                        replayed = True
                    continue
                if detail is not None and detail['committed']:
                    if info['decision_time'] != row['time']:
                        raise ValueError('missing durable Host decision')
                    decided = True
                    counts = m.setdefault('dispatch', {})
                    progress = detail['progress']
                    counts[progress] = counts.get(progress, 0) + 1
                if not legacy and not decided:
                    if status in ('stopped', 'halted'):
                        m[status] = m.get(status, 0) + 1
                        continue
                    counts = reasons[asset]
                    counts[status] = counts.get(status, 0) + 1
                m['actual'] += decided
                m['already_committed'] += status == 'already_committed'
                m['paused'] += bool(info['paused']) and decided
            last = index
            n += 1
            if coverage:
                coverage.sample(n, index)
            if n%env['recover_every'] == 0 and verified != n:
                raise ValueError('missing periodic Host recovery')
            if replayed:
                continue
            timed += 1
            elapsed = row['lateness']+row['seconds']
            overruns += elapsed > env['interval']
            _retain(tail, slots, elapsed)
    if complete and (truncated or outstanding or any(failures.values()) or verified != n or not segments):
        raise ValueError('incomplete Host verification')
    covered = slots if complete else last+1
    for asset,m in markets.items():
        seen = len(range(0,covered,env['stride'][asset])) - len(range(0,base,env['stride'][asset]))
        # In a fragment, observed commits beyond the last sample are known,
        # but the remaining due slots are not yet established misses.
        if not complete:
            seen += pending[asset]
        missed = seen - m['actual'] - m.get('stopped', 0) - m.get('halted', 0)
        m.update(missed=missed, unobserved=m['scheduled']-seen)
        if reasons[asset] or 'stopped' in m or 'halted' in m or 'unknown_committed' in m:
            m.setdefault('stopped', 0)
            m.setdefault('halted', 0)
            m.setdefault('unknown_committed', 0)
            m['missed_by_reason'] = dict(reasons[asset], schedule_skipped=missed-sum(reasons[asset].values()))
    result = dict(scope='offline synthetic Host/Portfolio/dispatch',environment=env,segments=segments,
                status='complete' if complete else 'fragment',executed=n,scheduled=slots-base,
                missed=covered-base-n,unobserved=slots-covered,markets=markets,truncated=truncated,
                overruns=overruns,recoveries=checks,recovery_failures=failures,
                recovery_consistent=not any(failures.values()) if checks else None,
                timed_samples=timed, scheduled_to_completion_p99_seconds=_p99(tail, timed))
    result['history_prefix'] = {a: 'recorded' if a in prefix_seen and a not in prefix_missing else 'unverified'
                                for a in MARKETS}
    result['history_identity'] = {}
    for asset in MARKETS:
        identity = dict(status='unverified' if asset in unbound or asset not in identities else 'consistent')
        if asset in identities:
            identity['simulation_id'] = identities[asset]
        result['history_identity'][asset] = identity
    if any('backup_every' in segment for segment in segments):
        result['backups'] = backups
    if 'observation_start' in env:
        result['excluded_before_slot'] = base
    if outstanding or any(incomplete.values()):
        result.update(recovery_incomplete=incomplete, pending_report_gaps=outstanding)
        if outstanding and not any(failures.values()):
            result['recovery_consistent'] = None
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    print(json.dumps(summarize(parser.parse_args().root), indent=2, allow_nan=False))
