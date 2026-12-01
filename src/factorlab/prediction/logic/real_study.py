"""Conditional Fed-count mathematics with the original public rules attached."""
from dataclasses import asdict
import json
from pathlib import Path
import re

from .expressions import Observation, Predicate
from .verification import LogicContext
from .payoffs import build_matrix


def fed_count_study(bundle):
    samples = [s for s in bundle['samples'] if s['contract']['source']['platform'] == 'polymarket'
               and s['contract']['event_id'] == '51456']
    samples.sort(key=lambda x: int(x['contract']['contract_id']))
    observation = Observation(subject='Federal Reserve', action='2026 counted rate reductions',
                              source='https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm',
                              criterion='Count under the public 25bps-unit rule, including emergency cuts',
                              mode='count', start='2026-01-01T00:00:00-05:00', end='2026-12-31T23:59:00-05:00')
    expressions, refs, legs = [], [], []
    template_results = []
    for sample in samples:
        contract, rule = sample['contract'], sample['rule']
        title = contract['question']
        if title == 'Will no Fed rate cuts happen in 2026?':
            operator, value = '==', '0'
        elif match := re.fullmatch(r'Will (\d+) Fed rate cuts? happen in 2026\?', title):
            operator, value = '==', match[1]
        elif title == 'Will 12 or more Fed rate cuts happen in 2026?':
            operator, value = '>=', '12'
        else:
            raise ValueError('unsupported Fed contract title')
        required = ('exact amount of cuts of 25 basis points in 2026',
                    'Emergency rate cuts outside of scheduled FOMC meetings will also count',
                    'December 31, 2026, 11:59 PM ET')
        if not all(phrase in rule['text'] for phrase in required) or rule['resolution_source'] != observation.source:
            raise ValueError('Fed settlement rule does not match the reviewed structured template')
        expressions.append(Predicate(observation, operator, value))
        refs.append(dict(contract_id=contract['contract_id'], version=rule['version'], text=rule['text'],
                         source=rule['source'], resolution_source=rule['resolution_source']))
        yes = next(outcome for outcome in contract['outcomes'] if outcome['side'] == 'YES')
        legs.append(dict(leg_id='polymarket:'+contract['contract_id']+':YES', market_id=contract['contract_id'],
                         platform='polymarket', outcome='YES', token_id=yes['token_id'], expression_index=len(expressions)-1))
        template_results.append(dict(contract_id=contract['contract_id'], expression=asdict(expressions[-1]),
                                     title_match=True, required_rule_spans_match=True, semantic_status='UNCONFIRMED'))
    if {(x.operator, x.value) for x in expressions} != {('==', str(i)) for i in range(12)} | {('>=', '12')}:
        raise ValueError('complete frozen 13-contract Fed count set required')
    context = LogicContext(expressions, premises=[Predicate(observation, '>=', '0')])
    assumption = ('Normal final settlement uses one shared nonnegative integer cut count. '
                  'This does not resolve unspecified cut-size rounding or exception settlement rules.')
    context.assumptions.append(assumption)
    proofs = [context.prove(relation, rule_refs=refs).to_dict()
              for relation in ('MutuallyExclusive', 'Exhaustive', 'Partition')]
    normal = dict(scenario_id='normal', settlements={leg['leg_id']: dict(status='normal') for leg in legs})
    unknown = dict(scenario_id='unresolved_exception', settlements={leg['leg_id']: dict(status='invalid') for leg in legs})
    scenarios = dict(complete=False, assumptions=['Exception clauses are not fully specified in the captured rules'],
                     scenarios=[normal, unknown])
    matrix = build_matrix(context, legs, scenarios, rule_refs=refs)
    # A separate conditional matrix is explicitly restricted, never the full market universe.
    conditional = build_matrix(context, legs, dict(complete=True, scenarios=[normal],
                              assumptions=['CONDITIONAL: normal final settlement only; excludes all exceptions']), rule_refs=refs)
    cross_sample = next((s for s in bundle['samples'] if s['contract']['contract_id'] == 'KXFED-27APR-T4.50'), None)
    cross = None
    if cross_sample:
        rate = Observation(subject='Federal Reserve', action='upper target rate after April 2027 meeting',
                           source='Federal Reserve official website', criterion='Upper bound in percent after meeting',
                           mode='snapshot', start='2027-04-28T00:00:00-04:00', end='2027-04-28T23:59:59-04:00')
        cross_context = LogicContext([expressions[0], Predicate(rate, '>', '4.50')],
                                     premises=[Predicate(observation, '>=', '0'), Predicate(rate, '>=', '0')])
        cross_context.assumptions.append('No identity is assumed between annual cut count and a later target-rate level')
        cross = dict(semantic_conflicts=['OBSERVABLE_MISMATCH', 'TIME_MISMATCH'],
                     proof=cross_context.prove('Equivalent', rule_refs=[refs[0], cross_sample['rule']]).to_dict())
    return dict(schema_version=1, study_id='fed-2026-count', source_kind='REAL',
                cross_platform_counterexample=cross,
                semantic_status='UNCONFIRMED', history_status='NOT_CHECKED',
                template_results=template_results, proofs=proofs, matrix=matrix,
                conditional_normal_matrix=conditional,
                semantic_conflicts=['CUT_SIZE_ROUNDING_UNSPECIFIED', 'EXCEPTION_PAYOUT_UNSPECIFIED'],
                cross_platform_rule_reviews=review_cross_platform_rules(bundle),
                automatic_matching_precision=None,
                precision_reason='Template span checks are not independent semantic labels')


def review_cross_platform_rules(bundle):
    samples = {(s['contract']['source']['platform'], s['contract']['contract_id']): s for s in bundle['samples']}
    reviews = []
    for candidate in bundle['candidates']:
        if not candidate['category'].startswith('cross_platform'):
            continue
        pair = [samples[tuple(key)] for key in candidate['contract_keys']]
        refs = [s['rule'] for s in pair]
        combined = ' '.join(r['text'] + ' ' + (r.get('secondary_text') or '') for r in refs)
        if 'consensus of media calls' in combined and 'all three sources call the race' in combined:
            conflicts = ['MEDIA_CALL_VS_INAUGURATION', 'ACCELERATED_RESOLUTION_FULL_RULES_MISSING',
                         'EXCEPTION_PAYOUT_UNSPECIFIED']
            example = dict(media_calls='Republican', inaugurated_party='Democratic',
                           status='CANDIDATE_SCENARIO_NOT_CONFIRMED_FEASIBLE_UNDER_FULL_RULES')
        elif candidate['category'] == 'cross_platform_semantic_conflict':
            conflicts = ['OBSERVABLE_MISMATCH', 'TIME_MISMATCH']
            example = dict(annual_cuts=0, later_target_rate_percent='4.25',
                           status='FEASIBLE_IN_INDEPENDENT_OBSERVATION_MODEL')
        else:
            conflicts = ['SETTLEMENT_SEMANTICS_UNCONFIRMED']
            example = None
        reviews.append(dict(candidate_id=candidate['candidate_id'], status='UNKNOWN',
                            semantic_status='UNCONFIRMED', conflicts=conflicts,
                            original_rules=refs, candidate_counterexample=example))
    return reviews


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    result = fed_count_study(json.loads(args.samples.read_text(encoding='utf-8')))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')
    print(json.dumps(dict(proofs=[(p['relation'], p['status']) for p in result['proofs']],
                         complete=result['matrix']['complete'])))


if __name__ == '__main__':
    main()
