from decimal import Decimal as D
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from factorlab.research.capital_execution import converted_delta
from factorlab.research.capital_precision import IntegerShortExecutor, derived_metrics
from factorlab.trading.contracts import Side
from factorlab.trading.portfolio_execution import PortfolioExecutor


@pytest.mark.parametrize('current,delta,expected', [
    ('1.25', '-3.9', '-3.25'), ('0', '-3.9', '-3'),
    ('-3', '-1.9', '-1'), ('-3', '1.9', '1'), ('-3', '3.9', '3.9')])
def test_fractional_long_integer_short_crossings(current, delta, expected):
    converted = converted_delta(D(current), D(delta), mode='D', fractionable=True, day=True)
    assert converted == D(expected)
    target = D(current) + converted
    if target < 0:
        assert target == target.to_integral_value()


def test_short_budget_clipping_uses_integer_units(monkeypatch):
    seen = []
    def allocate(self, plan, account, equity, order, step):
        seen.append(step)
        return order, ''
    monkeypatch.setattr(PortfolioExecutor, '_allocate_opening', allocate)
    executor = object.__new__(IntegerShortExecutor)
    for side in (Side.SELL, Side.BUY):
        order = {'record': NS(snapshot=NS(intent=NS(side=side)))}
        executor._allocate_opening({}, None, D(1000), order, D('.000001'))
    assert seen == [D(1), D('.000001')]


def test_metrics_use_prior_nav_and_absolute_position_concentration():
    dates = pd.date_range('2020-01-01', periods=2)
    daily = pd.DataFrame(dict(nav=[110., 99.], gross=[1., 1.], net=[.2, .2],
        effective_gross=[1., 1.], effective_net=[.2, .2], utilization=[.5, .5], cash=[10., 9.]), index=dates)
    decisions = pd.DataFrame(dict(date=dates, filled_notional=[50., 55.]))
    sleeves = pd.DataFrame(dict(date=dates, nav=[110., 99.],
        actual_positions=['{"LONG":"6", "SHORT":"-4"}'] * 2))
    execution = NS(prices=lambda day, symbols, field: dict(LONG=D(10), SHORT=D(10)))
    result = derived_metrics(daily, decisions, 100, sleeves, execution)
    assert result['total_gross_turnover'] == 1.
    assert result['mean_concentration_gross_weight_hhi'] == pytest.approx(.52)
    assert result['maximum_initial_margin_usd'] == 55.
    assert result['mean_short_exposure'] == pytest.approx(.4)
    assert result['sharpe_zero_hurdle'] == pytest.approx(0., abs=1e-12)
