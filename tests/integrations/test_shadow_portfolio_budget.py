import numpy as np
import pytest

from factorlab.strategies.risk_budget import BudgetState, combine_targets, risk_budget


SLEEVES = ('trend', 'swing', 'quiet', 'mixed')


def history(count):
    import datetime
    start = datetime.date(2020, 1, 1)
    return [((start + datetime.timedelta(days=i)).isoformat(),
             dict(zip(SLEEVES, (.001 + .005 * np.sin(i), -.001 + .009 * np.cos(i),
                                 .002 * np.sin(i / 3), .004 * np.cos(i / 2))))) for i in range(count)]


def test_day_63_month_gate_and_bounded_126_completed_history():
    budget = BudgetState(SLEEVES, 'dynamic')
    rows = history(140)
    for day, returns in rows[:62]:
        budget.append(day, returns)
    assert list(budget.update(rows[61][0]).values()) == [.25] * 4
    budget.append(*rows[62])
    first = budget.update(rows[62][0])
    assert list(first.values()) != [.25] * 4
    assert budget.information_date == rows[62][0]
    budget.append(*rows[63])
    assert budget.update(rows[63][0]) == first
    for row in rows[64:]:
        budget.append(*row)
    assert len(budget.history) == 126
    assert budget.history[0]['date'] == rows[14][0]
    with pytest.raises(ValueError, match='cutoff'):
        budget.update(rows[-2][0])
    weights = budget.update(rows[-1][0])
    assert sum(weights.values()) == pytest.approx(1.)
    assert all(.12 <= w <= .48 for w in weights.values())


def test_equal_does_not_reestimate():
    budget = BudgetState(SLEEVES, 'equal')
    for row in history(140):
        budget.append(*row)
    assert list(budget.update(budget.history[-1]['date']).values()) == [.25] * 4
    assert budget.information_date is None


def test_net_before_caps_and_scale_only_longs():
    targets = {'trend': {'A': 1., 'B': -1., 'TQQQ': 1.},
               'swing': {'A': -1., 'B': -.5, 'TQQQ': 1.}}
    target, diagnostic = combine_targets(targets, {'trend': .5, 'swing': .5}, ['A', 'B', 'TQQQ'])
    assert target['A'] == 0
    assert target['B'] == pytest.approx(-.2)
    assert target['TQQQ'] == pytest.approx(.35)
    assert diagnostic['pre_net_gross'] > diagnostic['raw_net_gross']
    assert diagnostic['target_effective'] <= 1.9


def test_effective_cap_scales_long_book_once_without_scaling_short_book():
    symbols = ['A', 'B', 'C', 'D', 'E', 'QQQ', 'TQQQ']
    sleeve = {s: 1. for s in symbols}
    sleeve['QQQ'] = -1.
    targets, diagnostic = combine_targets({'one': sleeve}, {'one': 1.}, symbols)
    assert targets['QQQ'] == pytest.approx(-.2)
    assert diagnostic['target_effective'] == pytest.approx(1.9)
    assert diagnostic['target_gross'] <= 1.65
    expected_scale = (1.9 - .2) / (6 * .35 + 2 * .35)
    assert targets['TQQQ'] == pytest.approx(.35 * expected_scale)
    assert targets['A'] == pytest.approx(targets['TQQQ'])


@pytest.mark.parametrize('count', [1, 2, 9])
def test_infeasible_dynamic_sleeve_counts_rejected(count):
    from factorlab.strategies.risk_budget import box_project

    with pytest.raises(ValueError, match='no unit-simplex'):
        box_project(np.ones(count) / count)
    with pytest.raises(ValueError, match='no bounded'):
        BudgetState(tuple(str(i) for i in range(count)), 'dynamic')


@pytest.mark.parametrize('count', range(3, 9))
def test_feasible_box_projection_preserves_unit_capital(count):
    from factorlab.strategies.risk_budget import box_project

    weights = box_project(np.linspace(-2., 3., count))
    assert weights.sum() == pytest.approx(1., abs=1e-12)
    assert (weights >= .12).all() and (weights <= .48).all()


@pytest.mark.parametrize('limits', [dict(short_cap=2., gross_cap=.1, effective_cap=.15),
                                   dict(short_cap=2., gross_cap=.6, effective_cap=.3),
                                   dict(short_cap=0., gross_cap=0., effective_cap=0.)])
def test_nondefault_caps_do_not_flip_long_direction(limits):
    targets, diagnostics = combine_targets(
        {'one': {'A': .7, 'TQQQ': -1.}}, {'one': 1.}, ['A', 'TQQQ'], **limits)
    assert targets['A'] >= 0.
    assert targets['TQQQ'] <= 0.
    assert diagnostics['target_gross'] <= limits['gross_cap'] + 1e-12
    assert diagnostics['target_effective'] <= limits['effective_cap'] + 1e-12


def test_exhausted_effective_room_cannot_reverse_long_direction():
    targets, diagnostic = combine_targets(
        {'one': {'A': .3, 'B': -1.277553757769694, 'TQQQ': -.5468755603901019}},
        {'one': 1.}, ['A', 'B', 'TQQQ'], short_cap=2., gross_cap=2.,
        effective_cap=.05056378869683274)
    assert targets['A'] == 0.
    assert diagnostic['target_effective'] == pytest.approx(.05056378869683274)


@pytest.mark.parametrize('weights', [[.5], [.5, .6], [-.1, 1.1], [np.nan, 1.]])
def test_invalid_capital_weights_rejected(weights):
    with pytest.raises(ValueError, match='capital weights'):
        BudgetState(('one', 'two'), 'equal', weights=weights)


def test_covariance_floor_allows_zero_returns():
    weights = risk_budget(np.zeros((63, 4)))
    np.testing.assert_allclose(weights, [.25] * 4, atol=1e-10)
