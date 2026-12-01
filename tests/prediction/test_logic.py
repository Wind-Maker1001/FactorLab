from dataclasses import replace
from decimal import Decimal
from itertools import product

import pytest

from factorlab.prediction.logic import (
    Observation, Predicate, Junction, LogicContext, RELATIONS, build_matrix,
    evaluate_portfolio, optimize_portfolio, parse_expression,
)
from factorlab.prediction.logic.expressions import evaluate


def observation(**changes):
    fields = dict(subject='index', action='value', source='official', criterion='published close',
                  mode='snapshot', start='2026-01-01T00:00:00+00:00', end='2026-01-01T00:00:00+00:00')
    return Observation(**(fields | changes))


def test_all_relations_and_boundaries():
    x = observation()
    high, low = Predicate(x, '>', '10'), Predicate(x, '<=', '10')
    context = LogicContext([high, low])
    for relation in ('Complementary', 'MutuallyExclusive', 'Exhaustive', 'Partition'):
        assert context.prove(relation).status == 'PROVED'
    assert context.prove('Equivalent').status == 'DISPROVED'
    assert context.prove('Implies').counterexample
    gap = LogicContext([high, Predicate(x, '<', '10')]).prove('Exhaustive')
    assert gap.status == 'DISPROVED'
    assert '10' in gap.counterexample.values()
    assert LogicContext([Predicate(x, '>', '11'), high]).prove('Implies').status == 'PROVED'
    assert LogicContext([high, high]).prove('Equivalent').status == 'PROVED'


def test_strict_time_boundaries():
    base = observation(mode='cumulative', action='happens', end='2026-02-01T00:00:00+00:00')
    inclusive = Predicate(base, 'occurred', '')
    exclusive = Predicate(replace(base, end_inclusive=False), 'occurred', '')
    assert LogicContext([exclusive, inclusive], cumulative_monotonicity=True).prove('Implies').status == 'PROVED'
    assert LogicContext([inclusive, exclusive], cumulative_monotonicity=True).prove('Implies').status == 'DISPROVED'
    empty = Predicate(replace(base, end=base.start, end_inclusive=False), 'occurred', '')
    assert LogicContext([empty], premises=[empty]).feasible_truth_states()['reason'] == 'INCONSISTENT_PREMISES'


def test_nonvacuous_proof_and_projection_limit():
    x = observation()
    a, b = Predicate(x, '>', '10'), Predicate(x, '<', '0')
    proof = LogicContext([a, b], premises=[a, b]).prove('Implies')
    assert proof.status == 'UNKNOWN' and proof.reason == 'INCONSISTENT_PREMISES'
    projection = LogicContext([a, b]).feasible_truth_states(max_states=1)
    assert not projection['complete'] and projection['reason'] == 'STATE_LIMIT'
    assert LogicContext([a, b], premises=[a, b]).feasible_truth_states()['complete'] is False


def test_time_source_and_cumulative_semantics():
    base = observation(mode='cumulative', action='happens')
    later = replace(base, end='2026-02-01T00:00:00+00:00')
    a, b = Predicate(base, 'occurred', ''), Predicate(later, 'occurred', '')
    assert LogicContext([a, b]).prove('Implies').status == 'DISPROVED'
    proof = LogicContext([a, b], cumulative_monotonicity=True).prove('Implies')
    assert proof.status == 'PROVED' and proof.assumptions
    snapshot = observation()
    future = replace(snapshot, end='2026-02-01T00:00:00+00:00')
    assert LogicContext([Predicate(snapshot, '>', '10'), Predicate(future, '>', '10')],
                        cumulative_monotonicity=True).prove('Implies').status == 'DISPROVED'
    assert LogicContext([Predicate(snapshot, '>', '10'), Predicate(replace(snapshot, source='other'), '>', '10')]).prove('Equivalent').status == 'DISPROVED'
    assert replace(snapshot, start='2026-01-01T01:00:00+01:00', end='2026-01-01T01:00:00+01:00').key == snapshot.key
    with pytest.raises(ValueError):
        observation(end='2026-01-01T00:00:00')


def test_open_closed_interval_partition():
    x = observation()
    below = Predicate(x, '<', '0')
    middle = Junction('and', (Predicate(x, '>=', '0'), Predicate(x, '<', '10')))
    above = Predicate(x, '>=', '10')
    assert LogicContext([below, middle, above]).prove('Partition').status == 'PROVED'
    overlap = Junction('and', (Predicate(x, '>=', '0'), Predicate(x, '<=', '10')))
    assert LogicContext([below, overlap, above]).prove('MutuallyExclusive').status == 'DISPROVED'


def test_categories_missing_result_and_logic_parser():
    x = observation(mode='category')
    a, b = Predicate(x, 'category', 'A'), Predicate(x, 'category', 'B')
    context = LogicContext([a, b])
    assert context.prove('MutuallyExclusive').status == 'PROVED'
    assert context.prove('Exhaustive').status == 'DISPROVED'
    assert LogicContext([a, b], premises=[Junction('or', (a, b))]).prove('Partition').status == 'PROVED'
    raw = dict(operator='not', operands=[dict(operator='>', value='10', observation=observation().__dict__)])
    assert evaluate(parse_expression(raw), {observation().key: 10})


def test_smt_against_independent_finite_threshold_cells():
    x = observation()
    expressions = [Predicate(x, op, value) for op, value in product(('>', '>=', '<', '<=', '==', '!='), ('0', '1'))]
    points = ('-1', '0', '0.5', '1', '2')
    for a, b in product(expressions, repeat=2):
        truth = [(evaluate(a, {x.key: v}), evaluate(b, {x.key: v})) for v in points]
        expected = dict(Equivalent=all(p == q for p, q in truth),
                        Complementary=all(p != q for p, q in truth),
                        Implies=all(not p or q for p, q in truth),
                        MutuallyExclusive=all(not(p and q) for p, q in truth),
                        Exhaustive=all(p or q for p, q in truth),
                        Partition=all(p != q for p, q in truth))
        context = LogicContext([a, b])
        projection = context.feasible_truth_states()
        assert projection['complete']
        assert {tuple(s['truth']) for s in projection['states']} == set(truth)
        for relation in RELATIONS:
            assert (context.prove(relation).status == 'PROVED') == expected[relation]


def matrix(exception=False):
    x = Predicate(observation(), '>', '10')
    legs = [dict(leg_id=side, market_id='synthetic', platform='fixture', outcome=side, expression_index=0) for side in ('YES', 'NO')]
    normal = dict(scenario_id='normal', settlements={side: dict(status='normal') for side in ('YES', 'NO')})
    scenarios = [normal]
    if exception:
        scenarios.append(dict(scenario_id='cancel', settlements={side: dict(status='refund', fixed_payout='0', refund_cost_fraction='1') for side in ('YES', 'NO')}))
    return build_matrix(LogicContext([x]), legs, dict(complete=True, assumptions=['Only these joint settlement scenarios allowed'], scenarios=scenarios))


def test_refunds_and_bounded_lp():
    m = matrix()
    result = optimize_portfolio(m, ['0.4', '0.4'], budget='8', maximum_quantities=['20', '20'])
    assert result['status'] == 'OPTIMAL'
    assert Decimal(result['minimum_profit']) == Decimal('2')
    assert Decimal(result['cost']) <= 8
    refund = matrix(True)
    result = optimize_portfolio(refund, ['0.4', '0.4'], budget='8', maximum_quantities=['20', '20'])
    assert Decimal(result['minimum_profit']) == 0
    assert not result['positive_theoretical_profit']
    assert evaluate_portfolio(refund, ['0.4', '0.4'], ['1', '1'])['minimum_profit'] == '0.0'
    assert optimize_portfolio(m, ['0.4', '0.4'], budget='0', maximum_quantities=['1', '1'], minimum_quantities=['1', '1'])['status'] == 'INFEASIBLE'
    with pytest.raises(ValueError):
        optimize_portfolio(m, ['0.4', '0.4'], budget='8', maximum_quantities=['Infinity', '1'])
    m['complete'] = False
    with pytest.raises(ValueError):
        evaluate_portfolio(m, ['0.4', '0.4'], ['1', '1'])
