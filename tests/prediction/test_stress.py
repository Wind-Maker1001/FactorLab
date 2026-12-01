"""Cash-flow extremes, runoff, coupled seeds and existing MC adapter checks."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

from factorlab.prediction.stress.model import Basket, Friction, simulate
from factorlab.prediction.stress.study import run


INPUT = Path(__file__).resolve().parents[2] / 'configs/research/pm04_scenario.json'


def basket():
    return Basket.read(json.loads(INPUT.read_text()))


def path(b=None, friction=None, seed=404, slots=1, capital=100., size=20.):
    return simulate((b or basket(), friction or Friction(), seed, 0, slots, .5, capital, size))


def test_complete_claim_cashflow_and_zero_fees():
    b = replace(basket(), probabilities=(1., 0., 0.))
    row = path(b, Friction(fee_rate=0))
    assert row['terminal_return'] == pytest.approx(1.2 / 200)
    assert row['utilization'] == pytest.approx(18.8 / 200)
    assert row['duration_days'] == 2
    assert row['incomplete'] == 0


def test_explicit_cost_refund_excludes_fees():
    b = replace(basket(), probabilities=(0., 0., 1.))
    row = path(b)
    expected = -20 * .48 - 20 * (.46 + .48) * .002
    assert row['terminal_return'] == pytest.approx(expected / 200)


def test_no_opportunity_has_no_cash_or_tail_artifact():
    row = path(friction=Friction(opportunity_rate=0))
    assert row['terminal_return'] == row['maximum_drawdown'] == row['utilization'] == 0
    assert row['settlement_wait_days'] is None


def test_settlement_wait_blocks_reinvestment():
    b = replace(basket(), probabilities=(1., 0., 0.))
    fast = path(b, Friction(fee_rate=0, resolution_days=0), slots=12, capital=10.)
    slow = path(b, Friction(fee_rate=0, settlement_delay_days=100), slots=12, capital=10.)
    assert slow['duration_days'] > fast['duration_days']
    assert slow['incomplete'] > 0  # Separate platform cash exhaustion creates imbalance.
    assert slow['terminal_return'] != fast['terminal_return']


def test_delay_zero_retains_complete_baskets_and_partial_is_exposed():
    baseline = path(slots=20)
    partial = path(friction=Friction(partial_probability=1), slots=20)
    assert baseline['incomplete'] == 0
    assert partial['incomplete'] > 0
    assert partial['maximum_drawdown'] > 0


def test_path_identity_is_independent_of_worker_count():
    data = json.loads(INPUT.read_text())
    options = dict(sizes=(8,), seeds=(404,), slots=3, resamples=9, names=['baseline', 'joint'])
    serial = run(data, workers=1, **options)
    parallel = run(data, workers=2, **options)
    assert serial['scenarios'] == parallel['scenarios']
    assert serial['paired_contrasts'] == parallel['paired_contrasts']


def test_independent_control_preserves_settlement_marginal_path():
    joint = Friction(settlement_delay_days=3)
    independent = replace(joint, shared_loading=0)
    assert path(friction=joint, slots=8) == path(friction=independent, slots=8)


def test_conditional_cost_gate_does_not_buy_nonpositive_signal():
    b = replace(basket(), cost_samples=(1.,), signal_cost_ceiling=1.)
    row = path(b, slots=8)
    assert row['opportunities'] == row['filled_legs'] == 0
    assert row['terminal_return'] == row['utilization'] == 0


def test_incomplete_payoff_input_fails():
    data = json.loads(INPUT.read_text())
    data['states'][0]['payoffs'] = [1]
    with pytest.raises(ValueError, match='complete state'):
        Basket.read(data)
