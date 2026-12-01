"""Freeze PM-03 indicative costs without converting them into executable quotes."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path


def build(study):
    rows = study['rows']
    if study['evidence_level'] != 'A' or not rows:
        raise ValueError('nonempty PM-03 level-A study required')
    ids = [row['leg_id'] for row in study['fed_book_coverage']]
    costs = [str(Decimal(1) - Decimal(row['indicative_edge'])) for row in rows]
    n = len(ids)
    normal = [dict(id=f'conditional_normal_{i}', payoffs=[int(j == i) for j in range(n)],
                   refunds=[0] * n, scenario_probability=1 / n) for i in range(n)]
    abnormal = dict(id='ASSUMED_TOTAL_LOSS_EXCEPTION', payoffs=[0] * n, refunds=[0] * n,
                    scenario_probability=0)
    anchor = dict(schema_version=1, evidence_level='A',
                  source='PM-03 level-A indicative basket cost only; not observed asks, fills or calibrated frictions',
                  calibration='EMPIRICAL_INDICATIVE_COST_ONLY; FRICTION_AND_OUTCOME_DISTRIBUTIONS_ARE_SCENARIOS',
                  legs=[dict(id=key, platform='polymarket', price=str(Decimal(1) / n)) for key in ids],
                  states=[*normal, abnormal], basket_cost_samples=costs, signal_cost_ceiling=1.,
                  provenance=dict(inputs=study['inputs'], historical_sources=study['historical_sources'],
                                  historical_raw_sha256=study['historical_raw_sha256'],
                                  relation_id=rows[0]['relation_id'], input_rows=len(rows),
                                  first_observation=min(r['time'] for r in rows),
                                  last_observation=max(r['time'] for r in rows),
                                  verification=study['verification'],
                                  original_economic_value_status=study['economic_value_status']),
                  notes='Equal per-leg price allocation and uniform normal outcomes are assumed, not historical leg prices or outcome probabilities. Sampling all indicative observations is an iid cost sensitivity, not episode frequency or a time-series bootstrap. Last exception state is an explicit adverse assumption, not a resolved rule. No all-state market guarantee.')
    sensitivity = []
    for bps in (0, 5, 10, 20, 50, 100):
        fee = Decimal(bps) / 10000
        edges = [Decimal(1) - Decimal(c) * (1 + fee) for c in costs]
        sensitivity.append(dict(assumed_fee_bps_of_notional=bps,
                                positive_indicative_observations=sum(e > 0 for e in edges),
                                observations=len(edges), mean_conditional_edge=str(sum(edges) / len(edges))))
    return anchor, dict(evidence='REAL_LEVEL_A_INDICATIVE_COST_PLUS_ASSUMED_FEE_SENSITIVITY',
                        generated_at=datetime.now(timezone.utc).isoformat(),
                        conditional_on='Normal partition payout 1; unknown fees are varied, not treated as known zero',
                        rows=sensitivity)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sensitivity', type=Path, required=True)
    args = parser.parse_args()
    anchor, sensitivity = build(json.loads(args.study.read_text()))
    for path, value in ((args.output, anchor), (args.sensitivity, sensitivity)):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('x') as stream:
            json.dump(value, stream, indent=2, allow_nan=False)


if __name__ == '__main__':
    main()
