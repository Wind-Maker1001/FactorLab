import numpy as np
import pandas as pd
import pytest

from factorlab.metrics.robustness import RobustnessOptions
from factorlab.research.cross_sectional_neutrality import (
    comparison_family, exposure_episodes, paired_inference, performance, realized_exposure,
)


def test_frozen_family_preserves_six_categories_and_both_metrics():
    family = comparison_family()
    assert len(family) == 152
    assert len({row['id'] for row in family}) == 152
    assert len({row['category'] for row in family}) == 6


def test_paired_sharpe_uses_same_blocks_and_preserves_calendar_gaps():
    index = pd.date_range('2025-01-01', periods=180, tz='UTC').delete(range(70, 90))
    rng = np.random.default_rng(1105)
    right = pd.Series(rng.normal(0, .01, len(index)), index=index)
    left = right+.002
    options = RobustnessOptions(bootstrap_repetitions=100, min_valid_days=60)
    evidence = paired_inference(left, right, options=options, identity='paired', metric='sharpe_diff')
    assert evidence['mean'] > 0
    assert evidence['hac_p_value'] < .05
    assert evidence['calendar_slots'] == 180
    assert evidence['bootstrap_ci_lower'] > 0
    with pytest.raises(ValueError, match='calendars differ'):
        paired_inference(left, right.iloc[1:], options=options, identity='bad', metric='mean_return')


def test_performance_includes_initial_capital_drawdown():
    result = performance([-.2, .1])
    assert result['max_drawdown'] == pytest.approx(.2)
    assert result['net_return'] == pytest.approx(-.12)


def test_partial_fill_realized_exposure_and_persistent_episode():
    grid = pd.date_range('2025-01-01', periods=4, freq='h', tz='UTC')
    target = pd.DataFrame([[.4, -.4]], index=grid[:1], columns=['A', 'B'])
    fills = pd.DataFrame([dict(timestamp=grid[1], symbol='A', side='BUY', quantity=4.),
                          dict(timestamp=grid[1], symbol='B', side='SELL', quantity=2.)])
    snapshots = pd.DataFrame(dict(timestamp=grid[1:], phase='open', equity=100., gross=60.,
                                  net_notional=20., reserved_utilization=.6))
    prices = pd.DataFrame(10., index=grid, columns=['A', 'B'])
    beta = pd.DataFrame(1., index=grid, columns=['A', 'B'])
    observed = realized_exposure(target, fills, snapshots, beta, prices)
    assert observed.target_net.eq(0).all()
    assert observed.actual_net.eq(.2).all()
    assert observed.actual_beta.eq(.2).all()
    assert observed.short_unfilled_weight.eq(.2).all()
    assert exposure_episodes(observed, 'actual_net', 1e-10)['maximum_hours'] == 3
