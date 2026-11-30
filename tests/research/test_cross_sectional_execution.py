import pandas as pd
import pytest

from factorlab.experiments.grid_exposure_benchmark import fifo_control
from factorlab.research.multi_mechanism_execution import replay


def inputs():
    index = pd.date_range('2024-01-01', periods=5, freq='h', tz='UTC')
    bars = {s: pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000.), index=index)
            for s in ['A', 'B']}
    rules = {s: dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01') for s in bars}
    return index, bars, rules


def test_observation_cutoff_keeps_inventory_and_extension_has_no_exit_fee():
    index, bars, rules = inputs()
    weights = pd.DataFrame(dict(A=[.4], B=[-.4]), index=index[:1])
    kwargs = dict(allow_short=True, slippage_bps=3, fee_rate=.0005,
                  participation=1, liquidate_terminal=False)
    short = replay(bars, weights, {}, rules, index[0], index[2], **kwargs)
    extended = replay(bars, weights, {}, rules, index[0], index[-1], **kwargs)
    pd.testing.assert_frame_equal(short['fills'], extended['fills'])
    assert short['residuals'] == extended['residuals']
    assert set(short['residuals']) == {'A', 'B'}
    assert 'final_liquidation' not in set(extended['fills'].reason)
    assert short['terminal']['equity'] == extended['terminal']['equity']
    assert short['metrics']['fees'] == extended['metrics']['fees']
    terminal = replay(bars, weights, {}, rules, index[0], index[-1],
                      allow_short=True, slippage_bps=3, fee_rate=.0005, participation=1)
    assert terminal['metrics']['fully_liquidated']
    assert terminal['metrics']['fees'] > extended['metrics']['fees']


def test_missing_prelisting_and_postexit_bars_are_not_synthetic_quotes():
    index, bars, rules = inputs()
    bars['B'].loc[:, :] = float('nan')
    weights = pd.DataFrame(dict(A=[.4], B=[0.]), index=index[:1])
    result = replay(bars, weights, {}, rules, index[0], index[-1],
        fee_rate=0, slippage_bps=0, participation=1, allow_short=True, allow_missing=True)
    assert set(result['fills'].symbol) == {'A'}
    assert result['daily'].equity.iloc[-1] == 10000


def test_missing_held_bar_rejects_unsupported_valuation():
    index, bars, rules = inputs()
    bars['A'].loc[index[2], :] = float('nan')
    weights = pd.DataFrame(dict(A=[.4], B=[0.]), index=index[:1])
    with pytest.raises(ValueError, match='held asset lacks an observed'):
        replay(bars, weights, {}, rules, index[0], index[-1],
            allow_short=True, allow_missing=True)


def test_nonzero_target_cannot_use_missing_execution_price():
    index, bars, rules = inputs()
    bars['A'].loc[index[1], :] = float('nan')
    weights = pd.DataFrame(dict(A=[.4], B=[0.]), index=index[:1])
    with pytest.raises(ValueError, match='target requires an unobserved'):
        replay(bars, weights, {}, rules, index[0], index[-1],
            allow_short=True, allow_missing=True)


@pytest.mark.parametrize('rate', [.001, .3, 1.])
def test_summary_mode_preserves_account_path_and_default(rate):
    index, bars, rules = inputs()
    weights = pd.DataFrame(dict(A=[.4, -.4], B=[-.4, .4]), index=index[:2])
    funding = {'A': pd.DataFrame(dict(timestamp=[index[2]], rate=[rate], mark=[100.]))}
    kwargs = dict(allow_short=True, reserve_policy=dict(trigger=.1, restore=.2))
    full = replay(bars, weights, funding, rules, index[0], index[-1], **kwargs)
    summary = replay(bars, weights, funding, rules, index[0], index[-1], capture_details=False, **kwargs)
    for key in ('daily', 'fills'):
        pd.testing.assert_frame_equal(full[key], summary[key], check_exact=True)
    for key in ('terminal', 'metrics', 'attribution', 'residuals', 'audit'):
        assert full[key] == summary[key]
    assert len(summary['snapshots']) < len(full['snapshots'])


def test_short_funding_and_shared_cash_not_sale_proceeds():
    index, bars, rules = inputs()
    bars['A'].loc[index[2]:, ['open', 'high', 'low', 'close']] = 110.
    bars['B'].loc[index[2]:, ['open', 'high', 'low', 'close']] = 90.
    weights = pd.DataFrame(dict(A=[.4], B=[-.4]), index=index[:1])
    funding = {s: pd.DataFrame(dict(timestamp=[index[2]], rate=[.01], mark=[100.])) for s in bars}
    result = replay(bars, weights, funding, rules, index[0], index[-1],
                    fee_rate=0, slippage_bps=0, participation=1, allow_short=True)
    assert result['metrics']['funding'] == 0
    assert result['daily'].equity.iloc[-1] == 10800
    assert result['residuals'] == {}
    after = [s for s in result['snapshots'] if s['phase'] == 'after_fill'][:2]
    assert all(s['cash'] == 10000 for s in after)
    assert after[-1]['entry_collateral'] == 8000
    assert after[-1]['available'] == 2000
    assert result['attribution'] == {'A': 360., 'B': 440.}


def test_direction_reversal_closes_both_sides_before_opening():
    index, bars, rules = inputs()
    weights = pd.DataFrame(dict(A=[.4, -.4], B=[-.4, .4]), index=index[:2])
    result = replay(bars, weights, {}, rules, index[0], index[-1],
                    fee_rate=0, slippage_bps=0, participation=1, allow_short=True)
    reversal = result['fills'].loc[lambda x: x.timestamp == index[2]]
    assert list(zip(reversal.symbol, reversal.side)) == [('A', 'SELL'), ('B', 'BUY'), ('A', 'SELL'), ('B', 'BUY')]
    assert result['metrics']['fully_liquidated']
    assert result['daily'].equity.iloc[-1] == 10000


def test_partial_cover_does_not_open_opposite_position():
    index, bars, rules = inputs()
    bars['A']['volume'] = [10000, 1, 0, 0, 0]
    weights = pd.DataFrame(dict(A=[-.4, .4], B=[0, 0]), index=index[:2])
    result = replay(bars, weights, {}, rules, index[0], index[-1],
                    fee_rate=0, slippage_bps=0, participation=1, allow_short=True)
    assert result['residuals'] == {'A': -39.}
    assert result['daily'].gross.iloc[-1] == .39
    assert result['daily'].net.iloc[-1] == -.39


def test_funding_exhaustion_terminates_without_new_orders_or_injection():
    index, bars, rules = inputs()
    weights = pd.DataFrame(dict(A=[.4, .4], B=[-.4, -.4]), index=index[:2])
    funding = {'B': pd.DataFrame(dict(timestamp=[index[2]], rate=[-1.], mark=[100.]))}
    result = replay(bars, weights, funding, rules, index[0], index[-1],
                    fee_rate=0, slippage_bps=0, participation=1, allow_short=True)
    assert result['terminal']['termination'] == 'default_with_liability'
    assert result['daily'].cash.iloc[-1] == 6000
    assert result['daily'].valuation_only.iloc[-1]
    assert pd.isna(result['daily']['return'].iloc[-1])
    assert (result['fills'].timestamp < index[2]).all()


def test_reserve_policy_reduces_both_sides_after_funding_without_injection():
    index, bars, rules = inputs()
    weights = pd.DataFrame(dict(A=[.4], B=[-.4]), index=index[:1])
    funding = {'A': pd.DataFrame(dict(timestamp=[index[2]], rate=[.3], mark=[100.]))}
    result = replay(bars, weights, funding, rules, index[0], index[-1],
        fee_rate=0, slippage_bps=0, participation=1, allow_short=True,
        reserve_policy=dict(trigger=.1, restore=.2))
    reductions = result['fills'].query("reason == 'buffer_reduction'")
    assert list(reductions.side) == ['SELL', 'BUY']
    assert list(reductions.quantity) == [6., 6.]
    snapshots = [s for s in result['snapshots'] if s['phase'] == 'after_fill'
                 and s.get('reason') == 'buffer_reduction']
    assert snapshots[-1]['available'] == 2000
    assert snapshots[-1]['cash'] == 8800
    assert snapshots[-1]['net_notional'] == 0
    assert result['daily'].equity.iloc[-1] == 8800
    assert result['terminal']['termination'] == 'paid_orderly_exit'


def test_reserve_opening_budget_includes_fees_on_both_sides():
    index, bars, rules = inputs()
    weights = pd.DataFrame(dict(A=[.5], B=[-.5]), index=index[:1])
    result = replay(bars, weights, {}, rules, index[0], index[-1],
        fee_rate=.001, slippage_bps=3, participation=1, allow_short=True,
        reserve_policy=dict(trigger=.1, restore=.2))
    entries = [s for s in result['snapshots'] if s['phase'] == 'after_fill'
               and s.get('reason') == 'target']
    assert entries[-1]['available'] >= 2000
    assert entries[-1]['entry_collateral'] < 8000
    assert result['daily'].equity.iloc[-1] < 10000


def test_signed_fifo_partial_cover_reversal_and_two_sided_fees():
    fills = pd.DataFrame(dict(side=['SELL', 'SELL', 'BUY', 'BUY'],
        executed_shares=[2., 1., 1., 3.], execution_price=[100., 120., 90., 110.],
        fee=[2., 1.2, .9, 3.3]))
    actual = fifo_control(fills, 115., allow_short=True)
    # Cover 1 at 90: +10; cover remaining 1@100,1@120 at110: 0;
    # residual long 1@110 marked115: +5. Total fees=7.4.
    assert actual['sold_fifo_net'] == pytest.approx(3.7)
    assert actual['residual_net'] == pytest.approx(3.9)
    assert sum(actual.values()) == pytest.approx(7.6)


def test_signed_fifo_reconciles_frictional_shared_account():
    index, bars, rules = inputs()
    weights = pd.DataFrame(dict(A=[.4, -.4], B=[-.4, .4]), index=index[:2])
    result = replay(bars, weights, {}, rules, index[0], index[-1],
                    fee_rate=.0005, slippage_bps=3, participation=1, allow_short=True)
    pnl = 0.
    for symbol in bars:
        fills = result['fills'].loc[lambda x: x.symbol.eq(symbol)].rename(
            columns={'quantity': 'executed_shares', 'price': 'execution_price'})
        pnl += sum(fifo_control(fills, 100., allow_short=True).values())
    assert result['daily'].equity.iloc[-1] == pytest.approx(10000+pnl, abs=1e-6)
    assert result['terminal']['entry_collateral'] == 0


def test_absolute_gross_rejects_offsetting_leverage():
    index, bars, rules = inputs()
    weights = pd.DataFrame(dict(A=[.8], B=[-.8]), index=index[:1])
    with pytest.raises(ValueError, match='gross'):
        replay(bars, weights, {}, rules, index[0], index[-1], allow_short=True)
