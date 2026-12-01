"""Reproducible level-A exploration of normalized PM-01 historical observations."""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path

import numpy as np

from .economics import evaluate, outcome_matches
from .episodes import Episodes

D = Decimal


def instant(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('observation time needs timezone')
    return result


def summary(values):
    if not values:
        return dict(count=0, mean=None, median=None, quantiles=None)
    array = np.array([float(v) for v in values])
    return dict(count=len(values), mean=float(array.mean()), median=float(np.median(array)),
                quantiles={str(q): float(np.quantile(array, q)) for q in [.01, .05, .25, .75, .95, .99]})


def explore(records, config):
    """Join at actual observation instants, never at future bucket boundaries.

    A prices are transaction/history observations, not executable asks. The
    output measures indicative deviations only, with no fictitious capacity,
    fee-net executable return, fill or realized strategy PnL.
    """
    start, end = instant(config['start']), instant(config['end'])
    if end <= start:
        raise ValueError('nonempty sample period required')
    max_age = timedelta(seconds=config['max_age_seconds'])
    max_skew = timedelta(seconds=config['max_skew_seconds'])
    gap = timedelta(seconds=config['episode_max_gap_seconds'])
    if min(max_age, max_skew) < timedelta(0):
        raise ValueError('negative alignment tolerance')
    selected, coverage, ignored = [], defaultdict(int), defaultdict(int)
    seen = set()
    for record in records:
        kind = record['kind']
        if kind not in {'PriceObservation', 'Trade'}:
            ignored[kind] += 1
            continue
        source = record['source']
        time = source.get('event_at') or source.get('platform_at')
        if not time:
            ignored['missing_historical_timestamp'] += 1
            continue
        at = instant(time)
        if not start <= at < end:
            continue
        if not source.get('raw_sha256') or not source.get('endpoint'):
            raise ValueError('historical observation needs raw source evidence')
        identity = (source['platform'], record['contract_id'], record.get('token_id'),
                    record.get('outcome'), time, record.get('trade_id'), str(record['price']))
        if identity in seen:
            ignored['duplicate_observation'] += 1
            continue
        seen.add(identity)
        price = D(str(record['price']))
        if not price.is_finite() or not 0 <= price <= 1:
            raise ValueError('historical price outside payout fraction')
        selected.append((at, record, price))
        coverage[source['platform']] += 1
    selected.sort(key=lambda row: row[0])
    trackers = Episodes(gap)
    overpriced_trackers = Episodes(gap)
    latest, rows, candidates = {}, [], 0
    # Optional fixed clock prevents offset hourly token samples from masquerading
    # as second-scale repeated basket measurements. Every record is available
    # before its evaluation boundary; no future bucket value is backfilled.
    grouped = defaultdict(list)
    grid_seconds = config.get('evaluation_grid_seconds')
    for source_at, record, price in selected:
        if grid_seconds:
            import math
            at = datetime.fromtimestamp(math.ceil(source_at.timestamp() / grid_seconds) * grid_seconds,
                                        tz=source_at.tzinfo)
        else:
            at = source_at
        if at < end:
            grouped[at].append((source_at, record, price))
    if grid_seconds and grouped:
        boundary, last_boundary = min(grouped), max(grouped)
        while boundary <= last_boundary:
            grouped.setdefault(boundary, [])
            boundary += timedelta(seconds=grid_seconds)
    matched_ids = set()
    for at, group in sorted(grouped.items()):
        updated = set()
        for source_at, record, price in group:
            for relation in config['relations']:
                if record['kind'] not in relation.get('record_kinds', ['PriceObservation', 'Trade']):
                    continue
                for leg in relation['matrix']['legs']:
                    if (record['source']['platform'] == leg['platform']
                            and record['contract_id'] == leg['market_id']
                            and outcome_matches(leg['outcome'], leg.get('token_id'),
                                                record.get('outcome'), record.get('token_id'))):
                        latest[(relation['relation_id'], leg['leg_id'])] = source_at, price
                        updated.add(relation['relation_id'])
        for relation in config['relations']:
            identity = relation['relation_id']
            if not grid_seconds and identity not in updated:
                continue
            ids = [leg['leg_id'] for leg in relation['matrix']['legs']]
            values = [latest.get((identity, key)) for key in ids]
            aligned = (all(v is not None for v in values)
                       and (bool(grid_seconds) or any(v[0] == at for v in values if v is not None)))
            if aligned:
                times = [v[0] for v in values]
                aligned = at - min(times) <= max_age and max(times) - min(times) <= max_skew
            if not aligned:
                # Missing coverage is censoring, never proof an opportunity ended.
                if identity in trackers.previous:
                    trackers.observe(identity, at, None)
                    overpriced_trackers.observe(identity, at, None)
                continue
            candidates += 1
            matched_ids.add(identity)
            result = evaluate(relation['matrix'], {k: D(1) for k in ids},
                              {k: v[1] for k, v in zip(ids, values)},
                              {k: D(0) for k in ids}, evidence_level='A',
                              relation=relation['verification'],
                              cost_fx=({k: D(v) for k, v in relation['cost_fx'].items()}
                                       if 'cost_fx' in relation else None),
                              payout_fx=({k: D(v) for k, v in relation['payout_fx'].items()}
                                         if 'payout_fx' in relation else None))
            # Incomplete semantic/history evidence still permits conditional
            # price exploration, never an unconditional payout guarantee.
            known_payouts = [p for p in result.state_payouts if p is not None]
            conditional_minimum = min(known_payouts) if known_payouts else None
            edge = None if conditional_minimum is None else conditional_minimum - result.total_cost
            trackers.observe(identity, at, edge)
            overpriced_trackers.observe(identity, at, None if edge is None else -edge)
            rows.append(dict(relation_id=identity, time=at.isoformat(),
                             category=relation['category'], evidence_level='A',
                             indicative_edge=None if edge is None else str(edge),
                             logically_verified=result.minimum_payout is not None,
                             minimum_payout=None if result.minimum_payout is None else str(result.minimum_payout),
                             conditional_state_minimum=None if conditional_minimum is None else str(conditional_minimum),
                             unknown_payout_states=sum(p is None for p in result.state_payouts),
                             executable=False, reason=result.reason))
    values = [D(row['indicative_edge']) for row in rows if row['indicative_edge'] is not None]
    positive = [v for v in values if v > 0]
    episodes = trackers.results()
    overpricing = overpriced_trackers.results()
    duration = dict(
        observed_positive_span_seconds=summary([D(str(e['observed_positive_span_seconds'])) for e in episodes]),
        bracketing_window_seconds=summary([D(str(e['bracketing_window_seconds'])) for e in episodes
                                           if e['bracketing_window_seconds'] is not None]),
        left_censored=sum(e['left_censored'] for e in episodes),
        right_censored=sum(e['right_censored'] for e in episodes))
    report = dict(schema_version=1, evidence_level='A', start=start.isoformat(), end=end.isoformat(),
                  categories=sorted({r['category'] for r in config['relations']}),
                  coverage=dict(coverage), ignored=dict(ignored), normalized_observations=len(selected),
                  relations_configured=len(config['relations']), relations_with_aligned_data=len(matched_ids),
                  candidate_observations=candidates,
                  logically_verified_observations=sum(row['logically_verified'] for row in rows),
                  positive_indicative_observations=len(positive),
                  independent_episodes=len({e['group_id'] for e in episodes}),
                  observed_positive_segments=len(episodes),
                  negative_indicative_observations=sum(v < 0 for v in values),
                  overpriced_episodes=len({e['group_id'] for e in overpricing}),
                  observed_overpriced_segments=len(overpricing), episode_duration=duration,
                  aligned_start=min((row['time'] for row in rows), default=None),
                  aligned_end=max((row['time'] for row in rows), default=None),
                  indicative_edge_distribution=summary(values),
                  positive_indicative_ratio=(len(positive) / len(values) if values else None),
                  after_fee_positive_ratio=None, economically_verified_episodes=None,
                  economic_value_status='NOT_IDENTIFIABLE_FROM_LEVEL_A',
                  counting='one conservative opportunity group per relation until observed nonpositive edge; gaps split censored segments, not independent opportunities',
                  executable_depth=None, fills=None, realized_pnl=None,
                  rows=rows, episodes=episodes, overpricing_episodes=overpricing)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observations', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    records = [json.loads(line) for line in args.observations.read_text(encoding='utf-8').splitlines() if line.strip()]
    config = json.loads(args.config.read_text(encoding='utf-8'))
    report = explore(records, config)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'study.json').write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in {'rows', 'episodes'}}, indent=2))


if __name__ == '__main__':
    main()
