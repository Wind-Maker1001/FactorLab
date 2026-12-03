import json
from pathlib import Path

import pytest

from factorlab.prediction.logic import LogicContext, Predicate
from factorlab.prediction.logic.real_study import fed_count_study
from factorlab.prediction.logic.expressions import Observation


FIXTURE = Path(__file__).parent/'fixtures/pm02-real-candidates.json'


@pytest.fixture(scope='module')
def bundle():
    return json.loads(FIXTURE.read_text(encoding='utf-8'))


def test_real_candidates_have_original_rules_not_synthetic_padding(bundle):
    candidates = bundle['candidates']
    assert len(candidates) >= 100
    identities = [tuple(sorted(tuple(k) for k in c['contract_keys'])) for c in candidates]
    assert len(identities) == len(set(identities))
    for sample in bundle['samples']:
        assert sample['rule']['text'] and sample['rule']['version']
        assert sample['rule']['source']['endpoint'].startswith('https://')
        assert sample['contract']['contract_id'] == sample['rule']['contract_id']
        assert '�' not in sample['rule']['text']
    assert all(c['status'] == 'UNKNOWN' for c in candidates)
    samples = {(s['contract']['source']['platform'], s['contract']['contract_id']): s for s in bundle['samples']}
    dates = [c for c in candidates if c['category'] == 'different_deadlines']
    assert dates
    for candidate in dates:
        assert len({samples[tuple(k)]['contract']['closes_at'] for k in candidate['contract_keys']}) == 2


def test_real_fed_partition_is_conditional_not_financial_admission(bundle):
    study = fed_count_study(bundle)
    assert all(p['status'] == 'PROVED' for p in study['proofs'])
    assert all(p['semantic_status'] == 'UNCONFIRMED' for p in study['proofs'])
    assert study['matrix']['complete'] is False
    normal = study['conditional_normal_matrix']
    assert normal['complete'] and len(normal['states']) == 13
    assert len(normal['legs']) == 13
    assert all(sum(int(x) for x in row) == 1 for row in normal['payoffs'])
    assert any('CONDITIONAL' in assumption for assumption in normal['assumptions'])
    assert study['automatic_matching_precision'] is None
    assert study['cross_platform_counterexample']['proof']['status'] == 'DISPROVED'
    assert study['cross_platform_counterexample']['proof']['counterexample']
    reviews = study['cross_platform_rule_reviews']
    assert len(reviews) == 3
    assert all(r['status'] == 'UNKNOWN' for r in reviews)
    assert sum('ACCELERATED_RESOLUTION_FULL_RULES_MISSING' in r['conflicts'] for r in reviews) == 2


def test_integer_domain_and_omitted_result_counterexample():
    x = Observation(subject='count', action='count', source='official', criterion='integer count',
                    mode='count', start='2026-01-01T00:00:00+00:00', end='2026-12-31T23:59:00+00:00')
    events = [Predicate(x, '==', str(i)) for i in range(12)]
    context = LogicContext(events, premises=[Predicate(x, '>=', '0')])
    result = context.prove('Exhaustive')
    assert result.status == 'DISPROVED'
    assert int(result.counterexample[x.key]) >= 12
    assert LogicContext(events + [Predicate(x, '>=', '12')], premises=[Predicate(x, '>=', '0')]).prove('Partition').status == 'PROVED'
