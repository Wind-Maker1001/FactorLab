"""Record necessary historical candidate gates without relaxing existing promotion rules."""
import argparse
import json
from pathlib import Path

import pandas as pd


def run(args):
    tracks = json.loads((args.tracks/'rank-tracks.json').read_text())
    paired = pd.read_csv(args.paired/'paired-daily-spreads.csv')
    rows = []
    for rank in range(1, 5):
        cases = [r for r in tracks if r['validation_rank'] == rank]
        if {r['case'] for r in cases} != {'base', 'double_cost', 'execution_stress', 'adverse_funding'}:
            raise ValueError('candidate assessment requires all frozen execution cases')
        base = next(r for r in cases if r['case'] == 'base')
        cash = paired.loc[paired.validation_rank.eq(rank)&paired.case.eq('base')&paired.benchmark.eq('CASH')]
        if len(cash) != 1:
            raise ValueError('candidate assessment requires paired cash inference')
        positive_base = base['all_investable'] and base['compounded_return'] > 0
        positive_cash_evidence = bool(cash.iloc[0]['mean'] > 0 and cash.iloc[0]['holm_p_value'] < .05)
        rows.append(dict(validation_rank=rank, positive_base_net_return=bool(positive_base),
            significant_positive_vs_cash=positive_cash_evidence,
            passes_necessary_historical_gates=bool(positive_base and positive_cash_evidence)))
    survivors = [r for r in rows if r['passes_necessary_historical_gates']]
    # Passing necessary gates does not waive any existing independent-OOS or promotion requirement.
    result = dict(candidates=rows,
        FINANCIAL_CONCLUSION='REQUIRES_FURTHER_EXISTING_GATES' if survivors else 'NO_QUALIFIED_CHALLENGER',
        independent_oos='NO_FROZEN_CANDIDATE', CHAMPION_PROMOTED=False,
        historical_research_is_fresh_oos=False,
        risk_mc='NOT_A_CANDIDATE_QUALIFICATION_SUBSTITUTE',
        promotion_rules_relaxed=False)
    args.output.write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('tracks', 'paired', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    run(parser.parse_args())
