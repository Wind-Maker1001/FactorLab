import numpy as np
import pandas as pd

from factorlab.metrics.robustness import RobustnessOptions
from factorlab.portfolio.construction import exposure_episodes, realized_exposure
from factorlab.metrics.robustness import paired_inference


def test_unknown_beta_is_not_a_neutral_observation():
    frame = pd.DataFrame({'beta': [.2, np.nan, .2]})
    result = exposure_episodes(frame, 'beta', 1e-10)
    assert result['frequency'] == 1.
    assert result['unavailable_observations'] == 1
    assert result['episodes'] == 2
    assert exposure_episodes(pd.DataFrame({'beta': [np.nan]}), 'beta', 1e-10)['frequency'] is None


def test_short_calendar_does_not_enter_invalid_bootstrap_range():
    index = pd.date_range('2025-01-01', periods=10, tz='UTC')
    x = pd.Series(np.linspace(-.01, .02, 10), index=index)
    evidence = paired_inference(x, x*.5, options=RobustnessOptions(bootstrap_block_days=30),
                                identity='short', metric='sharpe_diff')
    assert evidence['bootstrap_status'] == 'INSUFFICIENT_CALENDAR'


def test_fold_delayed_start_does_not_inherit_unsubmitted_history():
    grid = pd.date_range('2024-12-31 20:00', periods=9, freq='h', tz='UTC')
    target = pd.DataFrame([[.4, -.4]]*4, index=grid[:4], columns=['A', 'B'])
    start = pd.Timestamp('2025-01-01', tz='UTC')
    opens = grid[grid >= start]
    fills = pd.DataFrame(columns=['timestamp', 'symbol', 'side', 'quantity'])
    fills['quantity'] = fills.quantity.astype(float)
    snapshots = pd.DataFrame(dict(timestamp=opens, phase='open', equity=100., gross=0.,
                                  net_notional=0., reserved_utilization=0.))
    prices = pd.DataFrame(10., index=grid, columns=['A', 'B'])
    beta = pd.DataFrame(1., index=grid, columns=['A', 'B'])
    result = realized_exposure(target, fills, snapshots, beta, prices, delay_bars=2)
    assert result.target_gross.iloc[:2].eq(0).all()
    assert result.target_gross.iloc[2] == .8
