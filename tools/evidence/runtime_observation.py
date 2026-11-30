"""Read-only F03 evidence report; never a production acceptance decision.

Boundary JSON is {"markets": {NAME: {"release": "revision", "boundaries":
[{"at": ISO_UTC, "kind": "release"|"maintenance", "reason": TEXT}]}}}.
Health ``version`` is a monitor schema version, not a deployed revision.
All input timestamps must be timezone-aware ISO strings or epoch seconds.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path

TARGET_SECONDS = 72 * 3600
HOST_COUNTERS = ('swap_in_pages', 'swap_out_pages', 'oom_kill')


def timestamp(value):
    if isinstance(value, (int, float)):
        return float(value)
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('timestamps require a timezone')
    return parsed.timestamp()


def load_records(path):
    # Unlike the monitor's recovery-oriented loader, report inputs fail on corrupt lines.
    with Path(path).open(encoding='utf-8') as stream:
        return [json.loads(line) for line in stream if line.strip()]


def normalize(rows, *, health=False):
    result = []
    for record in rows:
        row = dict(record)
        if 'observed_at' not in row:
            row['observed_at'] = timestamp(row.get('observed_at_utc') or row['heartbeat'])
        if not health:
            runtime = row.get('runtime') or {}
            row['runtime_identity'] = {key: runtime.get(key) for key in
                                       ('pid', 'starts', 'revision', 'strategy_release')}
        if health and 'healthy' in row:
            row['alive'] = row['healthy']
            row['ready'] = row['healthy'] if row.get('account_recovered') is True else None
        result.append(row)
    return result


def intersect(left, right):
    result = []
    for a, b in left:
        for c, d in right:
            if max(a, c) < min(b, d):
                result.append((max(a, c), min(b, d)))
    return result


def merge(intervals):
    result = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def coverage(rows, start, end, max_gap, boundaries, *, health=False):
    rows = sorted((r for r in normalize(rows, health=health)
                   if start <= timestamp(r['observed_at']) <= end),
                  key=lambda r: timestamp(r['observed_at']))
    gaps, segments, changes = [], [], []
    if not rows:
        return dict(samples=0, gaps=[dict(start=start, end=end, kind='missing')],
                    intervals=[], boundaries=[])
    first, last = timestamp(rows[0]['observed_at']), timestamp(rows[-1]['observed_at'])
    if first > start:
        gaps.append(dict(start=start, end=first, kind='leading'))
    if last < end:
        gaps.append(dict(start=last, end=end, kind='trailing'))
    for old, new in zip(rows, rows[1:]):
        a, b = timestamp(old['observed_at']), timestamp(new['observed_at'])
        keys = ('pid', 'starts', 'restart_count', 'started_at', 'strategy_release', 'revision') if health else ('boot_id', 'counter_generation', 'runtime_identity')
        changed = [key for key in keys if old.get(key) != new.get(key)]
        if not health and (old.get('boot_id') is None or new.get('boot_id') is None):
            changed.append('boot_identity_missing')
        if not health:
            changed.extend(key + '_reset' for key in HOST_COUNTERS
                           if old.get(key) is not None and new.get(key) is not None
                           and new[key] < old[key])
        if changed:
            changes.append(dict(start=a, end=b, fields=changed))
        explicit = any(a < timestamp(item['at']) <= b for item in boundaries)
        healthy = not health or all(r.get('alive') is True and r.get('ready') is True for r in (old, new))
        if b - a > max_gap:
            gaps.append(dict(start=a, end=b, kind='sample_gap'))
        elif changed or explicit or not healthy:
            gaps.append(dict(start=a, end=b, kind='boundary' if changed or explicit else 'health_not_ready'))
        elif b > a:
            segments.append((a, b))
    return dict(samples=len(rows), gaps=gaps, intervals=merge(segments), boundaries=changes)


def resource_intervals(rows, start, end):
    rows = sorted((r for r in normalize(rows) if start <= timestamp(r['observed_at']) <= end), key=lambda r: timestamp(r['observed_at']))
    result = []
    for old, new in zip(rows, rows[1:]):
        same_generation = (old.get('boot_id') is not None and old.get('boot_id') == new.get('boot_id')
                           and old.get('counter_generation') == new.get('counter_generation'))
        if any(old.get(key) is not None and new.get(key) is not None
               and new[key] < old[key] for key in HOST_COUNTERS):
            same_generation = False
        deltas = {}
        for key in HOST_COUNTERS:
            a, b = old.get(key), new.get(key)
            deltas[key] = b - a if same_generation and a is not None and b is not None and b >= a else None
        groups, measurements = {}, {}
        for process in new.get('processes', []):
            group = process.get('cgroup')
            if group:
                path = group['path']
                measurements.setdefault(path, []).append(group)
                groups[path] = group  # Last process read is the explicit latest representative.
        result.append(dict(start=timestamp(old['observed_at']), end=timestamp(new['observed_at']),
                           counter_deltas=deltas, cgroups=list(groups.values()),
                           cgroup_measurements={path: dict(reads=len(values), snapshots=values,
                               conflicting_snapshots=any(value != values[0] for value in values),
                               measurement_span_seconds=None,
                               representative='last process read; read timestamps unavailable')
                               for path, values in measurements.items()},
                           cgroup_scope='Unique paths; overlapping ancestor groups must not be summed'))
    return result


def build_report(markets, metadata, *, start, end, as_of, max_gap_seconds):
    start, end, as_of = map(timestamp, (start, end, as_of))
    if not start < end <= as_of or max_gap_seconds <= 0 or len(markets) != 2:
        raise ValueError('require two markets, start < end <= as_of, and positive max gap')
    reports, common, pending = {}, [(start, end)], []
    for name, inputs in markets.items():
        info = metadata['markets'][name]
        boundaries = info['boundaries']
        for item in boundaries:
            if item['kind'] not in ('release', 'maintenance') or not item['reason']:
                raise ValueError('boundary requires release/maintenance kind and reason')
        capacity = coverage(inputs['capacity'], start, end, max_gap_seconds, boundaries)
        health = coverage(inputs['health'], start, end, max_gap_seconds, boundaries, health=True)
        intervals = intersect(capacity['intervals'], health['intervals'])
        if not info['release']:
            pending.append(f'{name}: release identity missing')
            intervals = []
        common = intersect(common, intervals)
        if capacity['gaps'] or health['gaps']:
            pending.append(f'{name}: incomplete coverage or runtime boundary')
        reports[name] = dict(release=info['release'], explicit_boundaries=boundaries,
                             capacity=capacity, health=health,
                             resources=resource_intervals(inputs['capacity'], start, end))
    common = merge(common)
    # Progress is the uninterrupted jointly observed suffix, not the sum of disjoint runs.
    latest_endpoint = common[-1][1] if common else None
    duration = common[-1][1] - common[-1][0] if common else 0
    trailing = end - latest_endpoint if latest_endpoint is not None else None
    if trailing is None or trailing > max_gap_seconds:
        pending.append('latest joint evidence is missing or stale')
    if duration < TARGET_SECONDS:
        pending.append('continuous dual-market observation is shorter than 72 hours')
    pending.append('economic evidence absent; economic acceptance gate pending')
    return dict(kind='F03_read_only_observation', window=dict(start=start, end=end, as_of=as_of),
                markets=reports, dual_market_intervals=common,
                observed_duration_seconds=duration, remaining_72h_seconds=max(0, TARGET_SECONDS-duration),
                latest_joint_observed_at=latest_endpoint, trailing_unobserved_seconds=trailing,
                joint_evidence_stale=trailing is None or trailing > max_gap_seconds,
                observed_covered_seconds=sum(b-a for a, b in common),
                rolling72h_is_acceptance=False, production_acceptance='PENDING',
                economic_gate='PENDING', pending_reasons=pending)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('window-start', 'window-end', 'as-of'):
        parser.add_argument('--' + option, required=True)
    parser.add_argument('--market', nargs=3, action='append', required=True,
                        metavar=('NAME', 'CAPACITY_JSONL', 'HEALTH_JSONL'))
    parser.add_argument('--boundaries', type=Path, required=True)
    parser.add_argument('--max-gap-seconds', type=float, required=True)
    args = parser.parse_args(argv)
    markets = {name: dict(capacity=load_records(capacity), health=load_records(health))
               for name, capacity, health in args.market}
    if len(args.market) != len(markets):
        parser.error('duplicate market names')
    report = build_report(markets, json.loads(args.boundaries.read_text(encoding='utf-8')),
                          start=args.window_start, end=args.window_end, as_of=args.as_of,
                          max_gap_seconds=args.max_gap_seconds)
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
