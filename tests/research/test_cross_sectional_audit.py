import pandas as pd
import pytest

from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.multi_mechanism_execution import replay


def test_independent_cash_funding_fifo_and_corrupted_cash_detection():
    index = pd.date_range('2024-01-01', periods=6, freq='h', tz='UTC')
    bars = {s: pd.DataFrame(dict(open=100., high=101., low=99., close=100., volume=10000.), index=index)
            for s in ['A', 'B']}
    rules = {s: dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01') for s in bars}
    targets = pd.DataFrame(dict(A=[.3, -.3], B=[-.3, .3]), index=index[:2])
    funding = {'A': pd.DataFrame(dict(timestamp=[index[2]], rate=[.001], mark=[101.]))}
    result = replay(bars, targets, funding, rules, index[0], index[-1],
        allow_short=True, participation=1)
    audit = audit_replay(result, funding, capital=10000, start=index[0],
        end=index[-1]+pd.Timedelta(hours=1))
    assert audit['passed'], audit
    assert sum(v['realized_net'] for v in audit['side_attribution'].values()) == pytest.approx(
        result['terminal']['cash']-10000)
    assert sum(v['fees'] for v in audit['side_attribution'].values()) == pytest.approx(result['metrics']['fees'])
    result['terminal']['cash'] += 1
    audit = audit_replay(result, funding, capital=10000, start=index[0],
        end=index[-1]+pd.Timedelta(hours=1))
    assert not audit['passed']
    assert abs(audit['errors_usdt']['cash']-1) < 1e-6


@pytest.mark.parametrize('weight', [.3, -.3, 0.])
def test_adverse_funding_debits_both_sides_over_actual_settlement_interval(weight):
    index = pd.date_range('2024-01-01', periods=6, freq='h', tz='UTC')
    bars = {'A': pd.DataFrame(dict(open=100., high=100., low=100., close=100.,
                                  volume=10000.), index=index)}
    rules = {'A': dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01')}
    targets = pd.DataFrame({'A': [weight]}, index=[index[0]])
    funding = {'A': pd.DataFrame(dict(timestamp=[index[0]-pd.Timedelta(hours=2), index[2]],
                                       rate=[0., 0.], mark=[100., 100.]))}
    if not weight:
        funding['A'] = funding['A'].iloc[1:]
    result = replay(bars, targets, funding, rules, index[0], index[-1],
                    allow_short=True, participation=1, fee_rate=0, slippage_bps=0,
                    adverse_hourly_rate_shift=.0001)
    assert result['metrics']['funding'] == pytest.approx(-1.2 if weight else 0.)
    audit = audit_replay(result, funding, capital=10000, start=index[0],
                        end=index[-1]+pd.Timedelta(hours=1), adverse_hourly_rate_shift=.0001)
    assert audit['passed'], audit
