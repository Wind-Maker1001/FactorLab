from factorlab.prediction.logic import LogicContext, Predicate
from factorlab.prediction.logic.expressions import Observation


def test_integer_domain_and_omitted_result_counterexample():
    x = Observation(subject='count', action='count', source='official', criterion='integer count',
                    mode='count', start='2026-01-01T00:00:00+00:00', end='2026-12-31T23:59:00+00:00')
    events = [Predicate(x, '==', str(i)) for i in range(12)]
    context = LogicContext(events, premises=[Predicate(x, '>=', '0')])
    result = context.prove('Exhaustive')
    assert result.status == 'DISPROVED'
    assert int(result.counterexample[x.key]) >= 12
    assert LogicContext(events + [Predicate(x, '>=', '12')], premises=[Predicate(x, '>=', '0')]).prove('Partition').status == 'PROVED'


def test_synthetic_partition_remains_conditional_and_semantically_unconfirmed():
    from factorlab.prediction.logic.payoffs import build_matrix

    observation = Observation(subject="synthetic count", action="count", source="synthetic",
        criterion="nonnegative integer", mode="count",
        start="2024-01-01T00:00:00+00:00", end="2024-12-31T23:59:00+00:00")
    expressions = [Predicate(observation, "==", str(i)) for i in range(3)]
    expressions.append(Predicate(observation, ">=", "3"))
    context = LogicContext(expressions, premises=[Predicate(observation, ">=", "0")])
    for relation in ("MutuallyExclusive", "Exhaustive", "Partition"):
        proof = context.prove(relation)
        assert proof.status == "PROVED"
        assert proof.semantic_status == "UNCONFIRMED"
    legs = [dict(leg_id=str(i), market_id=str(i), platform="synthetic",
        outcome="YES", expression_index=i) for i in range(4)]
    normal = dict(scenario_id="normal", settlements={leg["leg_id"]: dict(status="normal") for leg in legs})
    invalid = dict(scenario_id="unknown", settlements={leg["leg_id"]: dict(status="invalid") for leg in legs})
    full = build_matrix(context, legs, dict(complete=False, scenarios=[normal, invalid], assumptions=[]))
    assert full["complete"] is False
    conditional = build_matrix(context, legs, dict(complete=True, scenarios=[normal],
        assumptions=["CONDITIONAL: normal settlement only"]))
    assert conditional["complete"]
    assert len(conditional["states"]) == len(conditional["legs"]) == 4
    assert all(sum(int(value) for value in row) == 1 for row in conditional["payoffs"])
    assert any("CONDITIONAL" in assumption for assumption in conditional["assumptions"])
