"""Offline JSON study runner. Market inputs remain PM-01 records, not new schemas."""
import json
from pathlib import Path

from .expressions import parse_expression
from .verification import LogicContext
from .payoffs import build_matrix
from .portfolio import optimize_portfolio


def run_study(config):
    cases = []
    for case in config['cases']:
        context = LogicContext([parse_expression(x) for x in case['expressions']],
                               [parse_expression(x) for x in case.get('premises', [])],
                               cumulative_monotonicity=case.get('cumulative_monotonicity', False))
        proofs = [context.prove(relation, rule_refs=case['rule_refs'],
                                semantic_status=case['semantic_status']).to_dict() for relation in case['relations']]
        record = dict(case_id=case['case_id'], source_kind=case['source_kind'], proofs=proofs)
        if 'legs' in case:
            matrix = build_matrix(context, case['legs'], case['settlement_scenarios'], rule_refs=case['rule_refs'])
            record['matrix'] = matrix
            if 'portfolio' in case and matrix['complete']:
                record['portfolio'] = optimize_portfolio(matrix, **case['portfolio'])
        cases.append(record)
    real = [x for x in cases if x['source_kind'] == 'REAL']
    strict = [x for x in real if any(p['status'] == 'PROVED' and p['semantic_status'] == 'CONFIRMED' for p in x['proofs'])]
    return dict(schema_version=1, cases=cases,
                summary=dict(real_candidates=len(real), synthetic_cases=len(cases)-len(real),
                             strict_real_relations=len(strict),
                             real_unconfirmed=len(real)-len(strict)))


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    result = run_study(json.loads(args.config.read_text(encoding='utf-8')))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps(result['summary']))


if __name__ == '__main__':
    main()
