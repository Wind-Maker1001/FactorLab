"""Independent reconstruction must debit spot principal in its own wallet."""
import pandas as pd

from factorlab.research.cross_sectional_audit import audit_replay


def test_prefunded_cash_and_perpetual_collateral_reconstruct_separately():
    timestamp = pd.Timestamp('2026-01-01', tz='UTC')
    fills = pd.DataFrame([
        dict(timestamp=timestamp, symbol='spot:A', quantity=10, side='BUY', price=100, fee=1),
        dict(timestamp=timestamp, symbol='perp:A', quantity=10, side='SELL', price=101, fee=1)])
    result = dict(fills=fills, residuals={'spot:A': 10., 'perp:A': -10.},
        metrics=dict(fees=2., funding=1.), terminal=dict(cash=8999., equity=10009.,
            entry_collateral=1010., available=7989., wallets={
                'spot':dict(cash=3999., entry_collateral=0., available=3999.),
                'perpetual':dict(cash=5000., entry_collateral=1010., available=3990.)}))
    funding = {'perp:A':pd.DataFrame([dict(timestamp=timestamp+pd.Timedelta(hours=8),
        rate=.001, mark=100)])}
    options = dict(capital=10000, start=timestamp, end=timestamp+pd.Timedelta(days=1),
        spot_symbols=['spot:A'], spot_capital=5000)
    audit = audit_replay(result, funding, **options)
    assert audit['passed']
    result['terminal']['wallets']['spot']['cash'] += 10
    result['terminal']['wallets']['perpetual']['cash'] -= 10
    audit = audit_replay(result, funding, **options)
    assert not audit['passed']
    assert audit['errors_usdt']['spot_cash'] == 10
    assert audit['errors_usdt']['perpetual_cash'] == 10
