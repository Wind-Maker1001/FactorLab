from dataclasses import replace

import pandas as pd

from factorlab.research.cross_strategy.contracts import (
    AccountEquity, StrategyIdentity, StrategyInput, reconcile_shared_account,
)


def test_shared_attribution_conserves_equity_without_duplicate_capital():
    dates = pd.date_range('2024-01-01', periods=3)
    account = AccountEquity('acct', 'pool', 'USD', pd.Series([100., 160., 144.], index=dates),
        pd.Series([0., 50., 0.], index=dates), pd.Series(dates, index=dates), shared=True)
    def sleeve(name, pnl):
        return StrategyInput(StrategyIdentity(name, '1'), 'acct', 'USD', 'UTC', 'daily',
            pd.Series([0., .01, -.01], index=dates), pd.Series(dates, index=dates),
            attributed_pnl=pd.Series(pnl, index=dates), capital_employed=pd.Series([40., 40., 40.], index=dates))
    a, b = sleeve('a', [0., 6., -10.]), sleeve('b', [0., 4., -6.])
    zero = pd.Series(0., index=dates)
    result = reconcile_shared_account(account, (a, b), unallocated_net_pnl=zero)
    assert result['status'] == 'QUALIFIED'
    assert result['pnl_residual'].iloc[1:].eq(0).all()
    inflated = replace(b, capital_employed=pd.Series(100., index=dates))
    assert reconcile_shared_account(account, (a, inflated), unallocated_net_pnl=zero)['status'] == 'DATA_LIMITED'
    missing = replace(b, attributed_pnl=pd.Series([0., float('nan'), -6.], index=dates))
    assert reconcile_shared_account(account, (a, missing), unallocated_net_pnl=zero)['reason'] == 'MISSING_SHARED_ATTRIBUTION'
