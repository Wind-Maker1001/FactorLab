import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_portfolios import construct_targets
from factorlab.research.cross_sectional_neutrality import realized_exposure


def test_shortage_budget_applies_between_scheduled_rebalances():
    index = pd.date_range('2025-01-01', periods=3, tz='UTC')
    scores = pd.DataFrame([[6., 5., 4., 3., 2., 1.]]*3, index=index, columns=list('ABCDEF'))
    volatility = scores*0+1.
    volatility['A'] = .01
    scores.loc[index[1]:, 'C'] = np.nan
    target = construct_targets(scores, volatility, scores*0+1, method='risk_budget', k=3, rebalance_days=3)
    assert target.iloc[0].abs().sum() > .79
    assert target.iloc[1].abs().sum() <= .8*2/3+1e-12
    assert abs(target.iloc[1].sum()) < 1e-10


def test_open_exposure_uses_preceding_beta_not_current_bar_close():
    grid = pd.date_range('2025-01-01', periods=3, freq='h', tz='UTC')
    target = pd.DataFrame([[.4, -.4]], index=grid[:1], columns=['A', 'B'])
    fills = pd.DataFrame([dict(timestamp=grid[1], symbol='A', side='BUY', quantity=4.),
                          dict(timestamp=grid[1], symbol='B', side='SELL', quantity=4.)])
    snapshots = pd.DataFrame(dict(timestamp=grid[1:2], phase='open', equity=100., gross=80.,
                                  net_notional=0., reserved_utilization=.8))
    prices = pd.DataFrame(10., index=grid, columns=['A', 'B'])
    beta = pd.DataFrame([[1., 1.], [100., 1.], [100., 1.]], index=grid, columns=['A', 'B'])
    evidence = realized_exposure(target, fills, snapshots, beta, prices)
    assert evidence.actual_beta.iloc[0] == 0.
