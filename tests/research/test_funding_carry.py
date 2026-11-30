import pandas as pd
import pytest

from factorlab.research.funding_carry import append_observations, price_attribution
from factorlab.research.cross_sectional_data import ResearchPanel


def test_observed_prefix_rejects_later_price_and_settlement_revisions():
    index = pd.date_range('2026-01-01', periods=3, freq='h', tz='UTC')
    old_bars = pd.DataFrame({'close': [100., 101., 102.]}, index=index)
    new_bars = pd.DataFrame({'close': [900., 901., 103.]}, index=index)
    old_funding = pd.DataFrame(dict(timestamp=index, rate=[.01, .02, .03], mark=[100., 101., 102.]))
    revised = pd.DataFrame(dict(timestamp=index, rate=[.1, .2, .04], mark=[900., 901., 103.]))
    old = ResearchPanel({'A': old_bars}, {'A': old_funding}, {'A': {'contract': 'old'}}, [])
    new = ResearchPanel({'A': new_bars}, {'A': revised}, {'A': {'contract': 'new'}}, [])
    combined = append_observations(old, new, index[1])
    assert combined.bars['A'].close.tolist() == [100., 901., 103.]
    assert combined.funding['A'].rate.tolist() == [.01, .02, .04]
    assert combined.metadata == old.metadata


def test_reversal_splits_costs_and_preserves_reference_identity():
    fills = pd.DataFrame([
        dict(symbol='A', side='BUY', quantity=2, price=101, reference_price=100, fee=2),
        dict(symbol='A', side='SELL', quantity=3, price=109, reference_price=110, fee=3),
        dict(symbol='A', side='BUY', quantity=1, price=106, reference_price=105, fee=1),
    ])
    result = price_attribution(fills)
    assert result.loc['long', 'actual_price_pnl'] == 16
    assert result.loc['short', 'actual_price_pnl'] == 3
    assert result.loc['long', 'fees'] == 4
    assert result.loc['short', 'fees'] == 2
    assert result.loc['long', 'slippage'] == 4
    assert result.loc['short', 'slippage'] == 2
    assert result.actual_price_pnl.sum() == pytest.approx(
        result.reference_price_pnl.sum() - result.slippage.sum())


def test_open_inventory_is_not_realized_terminal_profit():
    fills = pd.DataFrame([dict(symbol='A', side='SELL', quantity=1,
                               price=99, reference_price=100, fee=1)])
    with pytest.raises(ValueError, match='fully liquidated'):
        price_attribution(fills)
