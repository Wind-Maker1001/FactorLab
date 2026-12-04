"""Offline policy accounting and point-in-time volume evidence."""
import pandas as pd
import pytest

from factorlab.cross_market.adapters import DatedFees, FeePeriod, USEquityAdapter
from factorlab.cross_market.calendar import us_calendar
from factorlab.cross_market.contracts import ContractError
from factorlab.cross_market.engine import ExecutionEngine
from factorlab.cross_market.execution_policy import OfflineExecutionPolicy

DAY = pd.Timestamp('2024-06-03')
PRIOR = pd.Timestamp('2024-05-31')


def engine(cash=1000., volume=100., **policy_args):
    calendar = us_calendar('2024-05-01', '2024-06-14')
    fees = DatedFees([FeePeriod('2024-05-01', '2024-06-30', minimum=5.)], 'SYNTHETIC')
    adapter = USEquityAdapter(calendar, None, None, fees)
    evidence = pd.DataFrame([dict(execution_date=DAY, instrument_id='a', date=PRIOR,
        known_at=calendar.at(PRIOR, 'close'), volume=volume, source='SYNTHETIC', share_basis_date=DAY)])
    policy = OfflineExecutionPolicy(evidence, participation=1., **policy_args)
    return ExecutionEngine(adapter, cash, execution_policy=policy)


def order(e, side, quantity, price=10.):
    return e.order('a', side, quantity, dict(raw_open=price, halted=False), DAY, {},
                   decision_at=e.adapter.calendar.at(PRIOR, 'close'))


def test_adverse_price_drives_affordability_basis_fees_and_settlement():
    e = engine(cash=115., slippage_bps=1000.)
    assert order(e, 'buy', 11.) == pytest.approx(10.)
    assert e.cash == pytest.approx(0.)
    assert e.cost_basis('a') == pytest.approx(115.)
    assert e.trades[-1]['price'] == 11.
    assert order(e, 'sell', 10.) == 10.
    assert e.cash == pytest.approx(85.)
    assert e.pending[0]['amount'] == pytest.approx(85.)
    assert e.available_cash() == pytest.approx(0.)
    assert e.trades[-1]['realized_pnl'] == pytest.approx(-30.)
    assert e.execution_audit[0]['status'] == 'PARTIAL_CANCELLED'
    assert e.execution_audit[0]['slippage'] == pytest.approx(10.)


def test_capacity_shared_across_orders_sides_and_only_actual_fills_consume():
    e = engine(cash=1000., volume=8., fill_ratio=.5)
    assert order(e, 'buy', 3.) == 3.
    assert order(e, 'sell', 3.) == 1.
    assert order(e, 'buy', 1.) == 0.
    assert [a['filled'] for a in e.execution_audit] == [3., 1., 0.]
    assert [a['status'] for a in e.execution_audit] == ['FILLED', 'PARTIAL_CANCELLED', 'REJECTED']
    assert e.execution_audit[-1]['capacity_after'] == 0.
    assert e.execution_audit[-1]['reason'] == 'VOLUME_CAPACITY'
    assert e.execution_audit[1]['unfilled'] == 2.


def test_rejected_cash_does_not_consume_capacity():
    e = engine(cash=1.)
    assert order(e, 'buy', 10.) == 0.
    assert e.execution_audit[-1]['capacity_after'] == 100.


@pytest.mark.parametrize('column,value,match', [
    ('known_at', pd.Timestamp('2024-06-03T15:00Z'), 'future volume'),
    ('known_at', pd.Timestamp('2024-05-31T15:00Z'), 'not completed'),
    ('date', DAY, 'prior completed'),
    ('date', pd.Timestamp('2024-06-04'), 'prior completed'),
    ('share_basis_date', PRIOR, 'share basis'),
])
def test_reject_noncausal_or_ambiguous_volume(column, value, match):
    e = engine()
    evidence = e.execution_policy.volumes.reset_index()
    evidence[column] = value
    with pytest.raises(ContractError, match=match):
        e.execution_policy = OfflineExecutionPolicy(evidence)
        order(e, 'buy', 1.)


def test_overnight_volume_after_decision_is_rejected_before_execution():
    e = engine()
    evidence = e.execution_policy.volumes.reset_index()
    evidence['known_at'] = pd.Timestamp('2024-06-03T12:00Z')
    e.execution_policy = OfflineExecutionPolicy(evidence)
    assert evidence.known_at.iloc[0] < e.adapter.calendar.at(DAY, 'open')
    with pytest.raises(ContractError, match='relative to decision_at'):
        order(e, 'buy', 1.)
    assert not e.trades


def test_direct_policy_order_requires_explicit_decision():
    e = engine()
    with pytest.raises(ContractError, match='explicit decision_at'):
        e.order('a', 'buy', 1., dict(raw_open=10., halted=False), DAY, {})


def test_explicit_split_conversion_is_not_applied_twice():
    # 100 pre-split shares have been declared as 200 execution-date shares.
    e = engine(volume=200., cash=10000.)
    e.lots['a'] = [dict(quantity=200., basis=1000., date=PRIOR)]
    assert order(e, 'sell', 250., price=5.) == 200.
    assert e.execution_audit[-1]['capacity'] == 200.
    assert e.execution_audit[-1]['share_basis_date'] == DAY
    assert e.trades[-1]['released_basis'] == 1000.


def test_run_keeps_nominal_valuation_and_exports_audit():
    from types import SimpleNamespace

    e = engine(cash=115., slippage_bps=1000.)
    columns = ['effective_date', 'available_at', 'instrument_id', 'kind', 'event_id']
    e.adapter.corporate_actions = SimpleNamespace(
        frame=pd.DataFrame(columns=columns), require_coverage=lambda *args: None)
    e.adapter.universe = SimpleNamespace(members=lambda *args: pd.DataFrame({'instrument_id': ['a']}))
    bars = pd.DataFrame([dict(date=DAY, instrument_id='a', raw_open=10., raw_close=12., halted=False)])
    targets = pd.DataFrame([dict(date=PRIOR, instrument_id='a', target_weight=1.)])
    result = e.run(bars, targets, DAY, DAY)
    assert result.trades.iloc[0].price == 11.
    assert result.positions.iloc[0].market_value == pytest.approx(120.)
    assert result.nav.iloc[0].nav == pytest.approx(120. / 115.)
    assert result.execution_audit.iloc[0].reference_price == 10.
    assert result.execution_audit.iloc[0].filled == 10.


def test_future_effective_action_is_not_applied_early():
    from types import SimpleNamespace

    e = engine()
    tomorrow = pd.Timestamp('2024-06-04')
    e.adapter.corporate_actions = SimpleNamespace(frame=pd.DataFrame([dict(
        effective_date=tomorrow, available_at=e.adapter.calendar.at(DAY, 'open'),
        instrument_id='a', kind='split', event_id='future', ratio=2.)]))
    e.lots['a'] = [dict(quantity=10., basis=100., date=PRIOR)]
    e.apply_actions(DAY, pd.DataFrame())
    assert e.quantity('a') == 10.
    assert not e.action_log


def test_default_path_keeps_nominal_execution_and_no_audit():
    e = engine()
    e.execution_policy = None
    assert order(e, 'buy', 2.) == 2.
    assert e.trades[-1]['price'] == 10.
    assert e.cash == 975.
    assert e.execution_audit == []
