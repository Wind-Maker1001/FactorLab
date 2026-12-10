"""Wallet-local reserve restoration and spot/perpetual funding contracts."""
import pandas as pd
import pytest

from factorlab.research.multi_mechanism_execution import replay

RULE = dict(stepSize=.001, minQty=.001, minNotional=1, tickSize=.01)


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
