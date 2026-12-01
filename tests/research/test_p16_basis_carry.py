import pandas as pd
import pytest

from factorlab.research.multi_mechanism_execution import replay
from factorlab.research.p16_basis_carry import run, signals


RULE = dict(stepSize=.001, minQty=.001, minNotional=1, tickSize=.01)


def inputs():
    grid = pd.date_range('2025-01-01', periods=180, freq='h', tz='UTC')
    spot, perp, funding = {}, {}, {}
    for i in range(6):
        s = f'A{i}'
        spot[s] = pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000.), index=grid)
        price = 101. + i
        perp[s] = pd.DataFrame(dict(open=price, high=price, low=price, close=price, volume=10000.), index=grid)
        funding[s] = pd.DataFrame(dict(timestamp=grid[::8], rate=.001 * (6-i), mark=price))
    eligible = pd.DataFrame(True, index=grid, columns=sorted(spot))
    return grid, spot, perp, funding, eligible


def test_signal_uses_completed_close_not_next_open_and_has_frozen_controls():
    grid, spot, perp, funding, eligible = inputs()
    args = spot, perp, funding, eligible, grid[169], grid[179]
    candidate, selected = signals(*args)
    assert selected[0]['symbols'] == ['A0', 'A1', 'A2', 'A3', 'A4']
    assert candidate.abs().sum(axis=1).iloc[0] == pytest.approx(.8)
    for f in perp.values():
        f.loc[grid[169]:, 'open'] = 1
    assert signals(*args)[0].equals(candidate)
    _, basis_selected = signals(*args, variant='basis_only')
    assert basis_selected[0]['symbols'] == ['A5', 'A4', 'A3', 'A2', 'A1']
    perp['A0'].loc[grid[168], 'close'] = 99
    assert 'A0' not in signals(*args)[1][0]['symbols']
    assert 'A0' in signals(*args, variant='funding_only')[1][0]['symbols']


def test_insufficient_five_pairs_is_cash_and_future_funding_is_not_observed():
    grid, spot, perp, funding, eligible = inputs()
    eligible.loc[:, ['A0', 'A1']] = False
    weights, _ = signals(spot, perp, funding, eligible, grid[169], grid[179])
    assert not weights.to_numpy().any()
    eligible.loc[:, :] = True
    for f in funding.values():
        f.loc[f.timestamp >= grid[169], 'rate'] = -999
    assert signals(spot, perp, funding, eligible, grid[169], grid[179])[1][0]['symbols'][0] == 'A0'


def test_missing_observed_funding_is_rejected_and_boundary_tie_is_cash():
    grid, spot, perp, funding, eligible = inputs()
    funding['A0'].loc[funding['A0'].timestamp == grid[160], 'rate'] = float('nan')
    with pytest.raises(ValueError, match='missing or nonfinite'):
        signals(spot, perp, funding, eligible, grid[169], grid[179])
    funding['A0'].loc[:, 'rate'] = .006
    funding['A5'].loc[:, 'rate'] = .002
    weights, selections = signals(spot, perp, funding, eligible, grid[169], grid[179])
    assert selections[0]['symbols'] == []
    assert not weights.to_numpy().any()


def test_exclusive_end_and_delayed_entry_do_not_consume_end_bar():
    grid, spot, perp, funding, eligible = inputs()
    rules = {s: RULE for s in spot}
    result = run(spot, perp, funding, rules, rules, eligible, grid[168], grid[172],
                 delay_bars=1, participation=1, slippage_bps=0)
    assert result['fills'].query("reason == 'target'").timestamp.min() == grid[169]
    assert result['fills'].query("reason == 'final_liquidation'").timestamp.max() == grid[172]
    first_nav = result['daily'].equity.iloc[-1]
    for f in list(spot.values()) + list(perp.values()):
        f.loc[grid[172]:, ['open', 'high', 'low', 'close']] = 9999
    rerun = run(spot, perp, funding, rules, rules, eligible, grid[168], grid[172],
                delay_bars=1, participation=1, slippage_bps=0)
    assert rerun['daily'].equity.iloc[-1] == first_nav


def test_dual_wallet_actual_fees_principal_funding_and_partial_mismatch():
    grid, spot, perp, funding, eligible = inputs()
    # The first executed bar is a funding timestamp: settlement precedes entry.
    start = grid[168]
    end = grid[171]
    for f in spot.values():
        f.loc[grid[167], 'volume'] = 10
    rules = {s: RULE for s in spot}
    result = run(spot, perp, funding, rules, rules, eligible, start, end,
        participation=.01, slippage_bps=0, liquidate_terminal=False)
    assert (result['fills'].timestamp == start).all()
    assert result['metrics']['funding'] == 0
    assert result['fills'].query("symbol.str.startswith('spot:')", engine='python').quantity.max() == pytest.approx(.1)
    assert result['hedge_mismatch_after_fills'].net_underlying_quantity.abs().max() > 1
    assert result['daily'].equity.iloc[-1] == pytest.approx(10000-result['metrics']['fees'])
    assert result['daily']['return'].iloc[0] == pytest.approx(-result['metrics']['fees']/10000)
    assert result['capital_policy']['spot_initial'] == 5000
    assert result['capital_policy']['perpetual_initial'] == 5000
    assert result['residuals']


def test_realized_funding_after_entry_credits_only_perpetual_and_terminal_pays_both_legs():
    grid, spot, perp, funding, eligible = inputs()
    rules = {s: RULE for s in spot}
    result = run(spot, perp, funding, rules, rules, eligible, grid[168], grid[177],
                 participation=1, slippage_bps=0)
    assert result['metrics']['funding'] > 0
    assert result['metrics']['fully_liquidated']
    assert set(result['fills'].reason) == {'target', 'final_liquidation'}
    assert result['daily'].equity.iloc[-1] == pytest.approx(
        10000 + result['metrics']['funding'] - result['metrics']['fees'])
    assert not any(getattr(e, 'symbol', '').startswith('spot:') for e in result['audit'] if hasattr(e, 'income_type'))


def test_dual_wallet_slippage_costs_both_legs_and_does_not_cross_fund():
    grid, spot, perp, funding, eligible = inputs()
    rules = {s: RULE for s in spot}
    result = run(spot, perp, funding, rules, rules, eligible, grid[168], grid[171],
                 participation=1, slippage_bps=10, spot_capital=100,
                 liquidate_terminal=False)
    fills = result['fills']
    spot_fills = fills[fills.symbol.str.startswith('spot:')]
    perp_fills = fills[fills.symbol.str.startswith('perp:')]
    assert ((spot_fills.quantity * spot_fills.price) + spot_fills.fee).sum() <= 100
    assert (perp_fills.quantity * perp_fills.reference_price).sum() > 3900
    assert (spot_fills.price > spot_fills.reference_price).all()
    assert (perp_fills.price < perp_fills.reference_price).all()
    assert result['daily'].equity.iloc[-1] == pytest.approx(
        10000 - result['metrics']['fees'] - fills.slippage_usdt.sum())


def reserve_replay(*, partial=False, fee_rate=0, slippage_bps=0, spot_capital=5000,
                   spot_funding=None):
    grid = pd.date_range('2025-01-01', periods=7, freq='h', tz='UTC')
    bars = {s: pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000.), index=grid)
            for s in ('spot:A', 'perp:A')}
    if partial:
        for frame in bars.values():
            frame.loc[grid[1]:, 'volume'] = 20
    weights = pd.DataFrame({'spot:A': [.4, .4], 'perp:A': [-.4, -.4]}, index=grid[[0, 1]])
    funding = {'perp:A': pd.DataFrame(dict(timestamp=[grid[2]], rate=[-.15], mark=[100.]))}
    if spot_funding is not None:
        funding['spot:A'] = spot_funding
    return replay(bars, weights, funding, {s: RULE for s in bars}, grid[1], grid[6],
        allow_short=True, fee_rate=fee_rate, slippage_bps=slippage_bps, participation=.1,
        liquidate_terminal=False, output_level='full', spot_symbols=['spot:A'],
        spot_capital=spot_capital, reserve_policy={'trigger': .1, 'restore': .2})


def test_empty_spot_funding_mapping_is_accepted_but_spot_settlements_rejected():
    assert reserve_replay(spot_funding=pd.DataFrame())['metrics']['funding'] == -600
    with pytest.raises(ValueError, match='spot cannot receive perpetual funding'):
        reserve_replay(spot_funding=pd.DataFrame({'timestamp': ['2025-01-01'], 'rate': [.1], 'mark': [100.]}))


def test_wallet_local_trigger_restores_each_reserve_with_linked_reduction():
    result = reserve_replay()
    trigger = next(s for s in result['snapshots'] if s['phase'] == 'trigger')
    # Combined available exceeds the pooled trigger, but perpetual is below its own.
    assert trigger['available'] == 1400
    assert trigger['wallets']['spot']['available'] == 1000
    assert trigger['wallets']['perpetual']['available'] == 400
    assert trigger['fraction'] == pytest.approx(.15)
    reduced = result['fills'].query("reason == 'buffer_reduction'")
    assert dict(zip(reduced.symbol, reduced.quantity)) == {'perp:A': 6., 'spot:A': 6.}
    # Scheduled target at the trigger timestamp cannot undo the defensive close.
    assert len(result['fills'].query("reason == 'target'")) == 2
    assert result['residuals'] == {'spot:A': 34., 'perp:A': -34.}
    wallets = result['terminal']['wallets']
    assert wallets['spot']['cash'] == 1600
    assert wallets['perpetual']['cash'] == 4400
    assert wallets['spot']['available'] == 1600
    assert wallets['perpetual']['available'] == 1000
    assert wallets['perpetual']['entry_collateral'] == 3400
    assert sum(w['equity'] for w in wallets.values()) == result['terminal']['equity']
    assert result['terminal']['unrealized'] == 0
    assert result['terminal']['spot_inventory_value'] == 3400


def test_partial_linked_reductions_retry_until_wallet_restore():
    result = reserve_replay(partial=True)
    reduced = result['fills'].query("reason == 'buffer_reduction'")
    assert len(reduced) == 6
    assert reduced.quantity.eq(2).all()
    assert reduced.unfilled.gt(0).any()
    assert result['terminal']['wallets']['perpetual']['available'] == 1000
    assert result['residuals'] == {'spot:A': 34., 'perp:A': -34.}
    assert len([s for s in result['snapshots'] if s['phase'] == 'trigger']) == 3


def test_wallet_restore_calculation_pays_actual_reduction_friction():
    result = reserve_replay(fee_rate=.001, slippage_bps=10)
    assert result['fills'].query("reason == 'buffer_reduction'").fee.gt(0).all()
    assert result['terminal']['wallets']['perpetual']['available'] >= 1000
    assert result['terminal']['wallets']['spot']['available'] >= 1000
    assert result['daily'].equity.iloc[-1] == pytest.approx(
        10000 + result['metrics']['funding'] - result['metrics']['fees']
        - result['fills'].slippage_usdt.sum())


def test_opening_reserve_uses_wallet_own_initial_capital_not_total():
    result = reserve_replay(spot_capital=1000)
    spot_fills = result['fills'].query("symbol == 'spot:A' and reason == 'target'")
    assert spot_fills.quantity.sum() == 8
    assert result['terminal']['wallets']['spot']['available'] >= 200
    assert result['terminal']['wallets']['perpetual']['available'] >= 1800
    assert not [s for s in result['snapshots'] if s['phase'] == 'trigger']


def test_existing_usdm_default_finances_short_without_spot_purchase_principal():
    grid = pd.date_range('2025-01-01', periods=4, freq='h', tz='UTC')
    bars = {'A': pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000.), index=grid)}
    w = pd.DataFrame({'A': [-.4]}, index=grid[:1])
    f = {'A': pd.DataFrame(dict(timestamp=[grid[1], grid[2]], rate=[.001, .001], mark=[100., 100.]))}
    result = replay(bars, w, f, {'A': RULE}, grid[1], grid[3], allow_short=True,
                    fee_rate=.001, slippage_bps=0, participation=1, liquidate_terminal=False)
    assert result['metrics']['fees'] == 4
    assert result['metrics']['funding'] == 4
    assert result['daily'].equity.iloc[-1] == 10000
    assert result['daily'].cash.iloc[-1] == 10000
    assert result['residuals'] == {'A': -40.}
