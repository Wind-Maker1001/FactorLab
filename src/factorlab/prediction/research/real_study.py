"""Build PM-03's frozen Fed study from PM-01 data and PM-02 proof artifacts."""
import argparse
import hashlib
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path

from .capacity import LATENCIES_MS, unavailable_curves
from .economics import outcome_matches
from .study import explore, instant, summary

D = Decimal


def run(observations, logic, protocol):
    matrix = logic['matrix']
    proof = next(p for p in logic['proofs'] if p['relation'] == 'Partition')
    verification = {key: proof[key] for key in ('status', 'semantic_status', 'history_status')}
    config = {**protocol, 'relations': [dict(relation_id='fed-2026-count-partition',
              category='2026 Federal Reserve rate-cut count', record_kinds=['PriceObservation'],
              matrix=matrix, verification=verification)]}
    study = explore(observations, config)
    study['protocol'] = protocol
    study['verification'] = verification
    study['source_kind'] = 'REAL'
    study['assumptions'] = matrix['assumptions']
    study['rule_refs'] = matrix['rule_refs']
    costs = [D(row['conditional_state_minimum']) - D(row['indicative_edge'])
             for row in study['rows'] if row['indicative_edge'] is not None]
    study['zero_payout_loss_scenario'] = dict(
        assumption='all purchased claims receive zero; hypothetical stress, not observed cancellation policy',
        entry_notional_per_unit_basket=summary(costs),
        loss_of_entry_capital_fraction='1', historical_fees='unknown, additional nonrefundable loss')
    # Independent observed books are kept distinct from historical-price joins.
    books = [r for r in observations if r['kind'] == 'OrderBookSnapshot']
    study['book_observations_by_platform'] = dict(Counter(r['source']['platform'] for r in books))
    by_contract = {}
    for record in books:
        by_contract.setdefault((record['source']['platform'], record['contract_id'], record.get('token_id')), []).append(record)
    legs = matrix['legs']
    leg_coverage = []
    for leg in legs:
        samples = by_contract.get((leg['platform'], leg['market_id'], leg.get('token_id')), [])
        sizes = []
        for record in samples:
            sizes.append(sum((D(level['quantity']) for level in record['levels']
                              if level['side'] == 'ask' and not level['derived']
                              and outcome_matches(leg['outcome'], leg.get('token_id'),
                                                  level['outcome'], level.get('token_id'))), D(0)))
        leg_coverage.append(dict(leg_id=leg['leg_id'], snapshots=len(samples),
                                 minimum_observed_ask_quantity=min(sizes) if sizes else None,
                                 maximum_observed_ask_quantity=max(sizes) if sizes else None))
    study['fed_book_coverage'] = leg_coverage
    study['complete_fed_book_coverage'] = all(row['snapshots'] for row in leg_coverage)
    intervals = []
    for samples in by_contract.values():
        times = sorted({instant(row['source']['received_at']) for row in samples})
        intervals.extend((b - a).total_seconds() for a, b in zip(times, times[1:]))
    reason = ('no simultaneous full-basket book coverage, no verified historical fee schedule, '
              'and no sequenced historical event stream')
    study['capital_curves'] = unavailable_curves(reason)
    study['latency_study'] = [dict(latency_ms=value, result=None, status='NOT_IDENTIFIABLE',
                                  reason='REST snapshots approximately 9-12 seconds apart are not a historical event stream; '
                                         'hourly price history cannot identify execution at this latency')
                             for value in LATENCIES_MS]
    study['snapshot_intervals_seconds'] = dict(min=min(intervals) if intervals else None,
                                               max=max(intervals) if intervals else None)
    return config, study


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observations', type=Path, required=True)
    parser.add_argument('--logic', type=Path, required=True)
    parser.add_argument('--protocol', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--summary', type=Path, required=True)
    args = parser.parse_args()
    records = [json.loads(line) for line in args.observations.read_text(encoding='utf-8').splitlines() if line.strip()]
    logic = json.loads(args.logic.read_text(encoding='utf-8'))
    protocol = json.loads(args.protocol.read_text(encoding='utf-8'))
    config, result = run(records, logic, protocol)
    result['inputs'] = {name: dict(filename=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                        for name, path in [('observations', args.observations), ('logic', args.logic),
                                           ('protocol', args.protocol)]}
    result['historical_sources'] = sorted({row['source']['endpoint'] for row in records
                                          if row['kind'] in {'Trade', 'PriceObservation'}})
    result['historical_raw_sha256'] = sorted({row['source']['raw_sha256'] for row in records
                                             if row['kind'] in {'Trade', 'PriceObservation'}})
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / 'config.json').write_text(json.dumps(config, default=str, indent=2), encoding='utf-8')
    (args.output / 'study.json').write_text(json.dumps(result, default=str, indent=2), encoding='utf-8')
    # Trace rows and entire copied rules belong in ignored evidence, not Git.
    compact = {key: value for key, value in result.items()
               if key not in {'rows', 'episodes', 'overpricing_episodes', 'rule_refs'}}
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(compact, default=str, indent=2), encoding='utf-8')
    if result['rows']:
        boundary = instant(result['rows'][0]['time'])
        sample = []
        for leg in logic['matrix']['legs']:
            matching = [r for r in records if r['kind'] == 'PriceObservation'
                        and r['source']['platform'] == leg['platform']
                        and r['contract_id'] == leg['market_id']
                        and r.get('token_id') == leg.get('token_id')
                        and r['source'].get('event_at')
                        and instant(r['source']['event_at']) <= boundary]
            sample.append(max(matching, key=lambda r: instant(r['source']['event_at'])))
        args.summary.with_name('real-sample.jsonl').write_text(
            '\n'.join(json.dumps(r, ensure_ascii=False) for r in sample) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in compact.items()
                      if key not in {'protocol', 'assumptions', 'fed_book_coverage'}}, default=str, indent=2))


if __name__ == '__main__':
    main()
