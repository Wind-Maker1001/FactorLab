"""Observed-sample metrics with explicit denominators; no exchange-wide estimates."""
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path

import numpy as np


def distribution(values):
    if not values:
        return {'n': 0, 'min': None, 'p50': None, 'p95': None, 'max': None}
    a = np.asarray(values)
    return dict(n=len(values), min=float(a.min()), p50=float(np.quantile(a, .5)),
                p95=float(np.quantile(a, .95)), max=float(a.max()))


def categories(title):
    text = title.lower()
    labels = []
    for name, terms in {
        'macro': ('inflation', 'cpi', 'gdp', 'unemployment'),
        'fed': ('fed ', 'fed rate', 'interest rate', 'basis point'),
        'crypto': ('bitcoin', 'ethereum', 'btc ', 'eth '),
        'candidate': ('nomination', 'election', 'president'),
        'cumulative_time': ('before ', 'by december', 'by june', 'happen in'),
        'numeric_threshold': ('above', 'below', 'at least', 'more than', 'hit $', 'over ', 'under '),
    }.items():
        if any(term in text for term in terms):
            labels.append(name)
    return labels or ['other']


def summarize(store):
    report = {}
    for platform in ['polymarket', 'kalshi']:
        contracts = {r['contract_id']: r for r in store.records(platform=platform, kind='Contract')}
        rules = {r['contract_id']: r for r in store.records(platform=platform, kind='ResolutionRule')}
        states = Counter(r['status'] for r in contracts.values())
        family = Counter(k for r in contracts.values() for k in categories(r['question']))
        timestamps = anomalies = missing = 0
        delays, intervals = [], []
        previous = {}
        span = {}
        books = empty = 0
        level_counts = []
        records = Counter()
        for r in store.records(platform=platform):
            records[r['kind']] += 1
            source = r['source']
            received = datetime.fromisoformat(source['received_at'])
            for field in ['event_at', 'platform_at']:
                value = source[field]
                if value is None:
                    missing += 1
                    continue
                timestamps += 1
                try:
                    instant = datetime.fromisoformat(value)
                    anomalies += int(instant.tzinfo is None or instant > received)
                except ValueError:
                    anomalies += 1
            if r['kind'] in {'Trade', 'PriceObservation'} and source['event_at']:
                t = source['event_at']
                kind = r['kind']
                bounds = span.setdefault(kind, [t, t])
                bounds[0], bounds[1] = min(bounds[0], t), max(bounds[1], t)
            if r['kind'] == 'OrderBookSnapshot':
                books += 1
                empty += int(not r['levels'])
                level_counts.append(sum(not v['derived'] for v in r['levels']))
                key = r['contract_id'], r['token_id'], r['observation']
                if key in previous:
                    intervals.append((received - previous[key]).total_seconds())
                previous[key] = received
            # Historical event age is not live feed latency.
            if r['kind'] in {'OrderBookSnapshot', 'OrderBookDelta'} and source['platform_at']:
                delays.append((received - datetime.fromisoformat(source['platform_at'])).total_seconds())
        complete = sum(bool(r['text'].strip()) for r in rules.values())
        failures = store.db.execute("SELECT count(*) FROM gaps WHERE platform=? AND reason LIKE 'public GET%'", (platform,)).fetchone()[0]
        report[platform] = {
            'unique_contracts': len(contracts), 'status_counts': dict(states),
            'title_heuristic_category_counts_multilabel': dict(family),
            'records': dict(records), 'history_spans': span,
            'book_successes': books, 'book_request_failures': failures,
            'book_request_failure_rate': failures / (books + failures) if books + failures else None,
            'empty_books': empty, 'empty_book_rate': empty / books if books else None,
            'native_level_count': distribution(level_counts),
            'timestamp_present': timestamps, 'timestamp_missing': missing,
            'timestamp_anomalies': anomalies, 'timestamp_anomaly_rate': anomalies / timestamps if timestamps else None,
            'snapshot_or_delta_age_seconds_not_network_latency': distribution(delays),
            'observed_snapshot_intervals_seconds': distribution(intervals),
            'rules_nonempty': complete, 'rules_total': len(rules),
            'rules_nonempty_rate': complete / len(rules) if rules else None,
            'rules_resolution_source_present': sum(bool(r['resolution_source']) for r in rules.values()),
        }
    report['gaps'] = [{'platform': p, 'reason': reason, 'count': count}
                      for p, reason, count in store.db.execute('SELECT platform,reason,count(*) FROM gaps GROUP BY platform,reason')]
    report['runs'] = [dict(zip(['started_at', 'ended_at', 'inserted', 'duplicates'], row)) for row in
                      store.db.execute('SELECT started_at,ended_at,inserted,duplicates FROM runs')]
    report['storage'] = {'sqlite_bytes': (store.root / 'prediction.sqlite').stat().st_size,
                         'raw_bytes': sum(p.stat().st_size for p in (store.root / 'raw').glob('*.bin'))}
    receipts = store.root / 'requests.jsonl'
    if receipts.exists():
        status = Counter()
        elapsed = []
        raw_by_time = {}
        first = last = None
        with receipts.open(encoding='utf-8') as stream:
            for line in stream:
                r = json.loads(line)
                status[str(r['status'])] += 1
                elapsed.append(r['elapsed_seconds'])
                instant = datetime.fromisoformat(r['received_at'])
                first = min(first, instant) if first else instant
                last = max(last, instant) if last else instant
        seconds = (last-first).total_seconds() if first else 0
        report['http_status_counts'] = dict(status)
        report['http_elapsed_seconds'] = distribution(elapsed)
        report['storage']['collection_span_seconds'] = seconds
        report['storage']['raw_bytes_per_observed_second'] = report['storage']['raw_bytes'] / seconds if seconds else None
        report['storage']['growth_interpretation'] = 'metadata plus history bootstrap; not steady-state forward storage rate'
    return report
