from dataclasses import asdict
import json
from pathlib import Path

import pytest

from factorlab.prediction.logic.parsing import interpret, verify_interpretations
from factorlab.prediction.logic.study import run_study
from test_logic import observation, matrix
from factorlab.prediction.logic import LogicContext, Predicate, build_matrix, optimize_portfolio


def test_evidence_and_semantic_confirmation_are_not_proofs():
    rule = dict(version='source-version', text='Official close above ten. Refund on cancellation.')
    template = dict(expression=dict(operator='>', value='10', observation=asdict(observation())),
                    evidence=[dict(start=0, end=len('Official close above ten.'), quote='Official close above ten.')],
                    semantic_status='UNCONFIRMED')
    interpretation = interpret('m1', rule, template)
    proof = verify_interpretations([interpretation, interpretation], 'Equivalent')
    assert proof.status == 'PROVED' and proof.semantic_status == 'UNCONFIRMED'
    unknown = interpret('m2', rule, None)
    assert verify_interpretations([interpretation, unknown], 'Equivalent').status == 'UNKNOWN'
    template['semantic_status'] = 'CONFIRMED'
    with pytest.raises(ValueError):
        interpret('m1', rule, template)
    template['confirmation_basis'] = 'Reviewed all settlement clauses against original source.'
    assert interpret('m1', rule, template).semantic_status == 'CONFIRMED'
    template['evidence'][0]['quote'] = 'changed rule'
    with pytest.raises(ValueError):
        interpret('m1', rule, template)


def test_exception_unknown_invalid_and_delayed_payouts():
    predicate = Predicate(observation(), '>', '10')
    legs = [dict(leg_id='m:YES', market_id='m', platform='fixture', outcome='YES', expression_index=0)]
    scenarios = dict(complete=True, assumptions=['Explicit fixture only'], scenarios=[
        dict(scenario_id='delay', settlements={'m:YES': dict(status='postponed', fixed_payout='0.5',
             refund_cost_fraction='0', settled_at='2027-01-01T00:00:00+00:00')})])
    result = build_matrix(LogicContext([predicate]), legs, scenarios)
    assert result['complete']
    assert result['states'][0]['settlements']['m:YES']['settled_at'].startswith('2027')
    scenarios['scenarios'][0]['settlements']['m:YES'] = dict(status='invalid')
    result = build_matrix(LogicContext([predicate]), legs, scenarios)
    assert not result['complete'] and 'UNSPECIFIED_EXCEPTION_PAYOUT:m:YES' in result['reasons']


def test_finite_caps_constraints_and_no_opportunity():
    result = optimize_portfolio(matrix(), ['0.4', '0.4'], budget=100,
                                maximum_quantities=[2, 2],
                                quantity_constraints=[dict(coefficients=[1, 1], upper_bound=2)])
    assert result['status'] == 'OPTIMAL' and float(result['minimum_profit']) == pytest.approx(.2)
    result = optimize_portfolio(matrix(), ['0.6', '0.6'], budget=100, maximum_quantities=[2, 2])
    assert result['status'] == 'OPTIMAL' and not result['positive_theoretical_profit']


def test_end_to_end_offline_study():
    root = Path(__file__).resolve().parents[2]
    config = json.loads((root/'configs/research/prediction/pm-02.json').read_text())
    result = run_study(config)
    assert result['summary'] == dict(real_candidates=0, synthetic_cases=1, strict_real_relations=0, real_unconfirmed=0)
    case = result['cases'][0]
    assert all(p['status'] == 'PROVED' for p in case['proofs'])
    assert case['matrix']['complete']
    assert not case['portfolio']['positive_theoretical_profit']
