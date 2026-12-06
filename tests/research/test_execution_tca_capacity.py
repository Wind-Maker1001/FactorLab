from decimal import Decimal as D
from types import SimpleNamespace

import pandas as pd
import pytest

from factorlab.research.execution_tca.capacity import ImpactModel, fixed_fill_impact


def test_impact_has_explicit_units_and_sqrt_scaling():
    model = ImpactModel(D('.5'), '1 hour', 'base_units', 'SCENARIO_ASSUMPTION', 'sensitivity')
    assert model.fraction(D(1), D(100), D('.02')) == D('.001')
    assert model.fraction(D(4), D(100), D('.02')) == D('.002')
    with pytest.raises(ValueError, match='V'):
        model.fraction(D(1), D(0), D('.02'))
    with pytest.raises(ValueError, match='source'):
        ImpactModel(D(1), '1 hour', 'base_units', 'CALIBRATED', '')


def test_incremental_overlay_preserves_embedded_costs_and_instrument_units():
    fills = pd.DataFrame([
        dict(symbol='BTCUSDT', notional=100, fee=1, slippage_cost=2, unfilled=1),
        dict(symbol='DOGEUSDT', notional=100, fee=1, slippage_cost=2, unfilled=100),
    ])
    result = SimpleNamespace(fills=fills, initial_capital=1000, daily=pd.DataFrame(dict(equity=[990])),
                             diagnostics=dict(fill_rate=.5))
    zero = ImpactModel(D(0), '1 hour', 'base_units', 'SCENARIO_ASSUMPTION', 'sensitivity')
    baseline = fixed_fill_impact(result, zero, lambda fill: (D(1), D(100), D('.02')))
    assert baseline['fixed_fill_scenario_terminal_nav'] == 990
    model = ImpactModel(D(1), '1 hour', 'base_units', 'SCENARIO_ASSUMPTION', 'sensitivity')
    scenario = fixed_fill_impact(result, model, lambda fill: (D(1), D(100), D('.02')))
    assert scenario['incremental_impact_cash_cost'] == D('.4')
    assert scenario['fixed_fill_scenario_terminal_nav'] == D('989.6')
    assert scenario['unsubmitted_target_shortfall_by_instrument'] == {'BTCUSDT': D(1), 'DOGEUSDT': D(100)}
    assert result.daily.equity.iloc[-1] == 990
    assert scenario['baseline_embedded_slippage'] == 4
    assert scenario['baseline_fees'] == 2
