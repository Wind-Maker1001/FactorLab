"""Daily equity, paired inference, and discrete cost-identification contracts."""
import numpy as np
import pandas as pd
import pytest

from factorlab.research.strategy_stress.evaluation import (
    break_even_cost, common_metrics, paired_comparison,
)


def daily(returns):
    returns = np.asarray(returns, dtype=float)
    return pd.DataFrame({"net_return": returns, "equity": 100 * np.cumprod(1 + returns)},
                        index=pd.date_range("2020-01-01", periods=len(returns)))


def test_initial_loss_is_in_drawdown_and_fractional_cvar():
    result = common_metrics(daily([-.2, .1]), pd.DataFrame(), initial_capital=100,
                            cvar_level=.75)
    assert result["max_drawdown"] == pytest.approx(.2)
    assert result["cvar"] == pytest.approx(.2)
    assert result["net_return"] == pytest.approx(-.12)
    assert result["sortino"] == pytest.approx(-.05 / np.sqrt(.02) * np.sqrt(252))


def test_actual_fees_turnover_and_separate_order_diagnostics():
    history = daily([-.1, .1])
    fills = pd.DataFrame({"fee": [1., 2.], "slippage_cost": [.5, .5],
                          "notional": [10., 18.]}, index=history.index)
    result = common_metrics(history, fills, initial_capital=100,
                            diagnostics={"fill_rate": .4, "risk_exit_count": 1})
    assert result["costs"] == 4
    assert result["turnover"] == pytest.approx(.3)
    assert result["fill_rate"] == .4
    assert result["risk_exit_count"] == 1


def test_equity_must_reconcile_and_pair_calendar_cannot_be_inner_joined():
    history = daily([.01, -.02])
    bad = history.copy()
    bad.iloc[0, bad.columns.get_loc("equity")] += 1
    with pytest.raises(ValueError, match="reconcile"):
        common_metrics(bad, pd.DataFrame(), initial_capital=100)
    with pytest.raises(ValueError, match="identical trading calendars"):
        paired_comparison(history, history.iloc[1:], initial_capital=100)


def test_paired_stationary_draws_preserve_identical_paths():
    history = daily(np.tile([.01, -.02, .03, -.005], 30))
    result = paired_comparison(history, history, initial_capital=100,
                               bootstrap_options={"repetitions": 100, "random_seed": 7})
    assert np.all(result["delta"] == 0)
    assert np.all(result["bootstrap_ci_lower"] == 0)
    assert np.all(result["bootstrap_ci_upper"] == 0)


def test_cost_search_retains_all_nonmonotonic_brackets_and_no_extrapolation():
    result = break_even_cost(pd.DataFrame({"cost_multiplier": [0, 1, 2, 3, 4],
                                          "net_return": [.2, -.1, .1, 0, -.3]}))
    assert result["sign_change_brackets"] == [(0., 1.), (1., 2.)]
    assert result["sampled_break_even_costs"] == [3.]
    assert result["profitable_sampled_costs"] == [0., 2.]
    assert result["interpolated"] is False
    assert break_even_cost(pd.DataFrame({"cost_multiplier": [0, 1],
                                        "net_return": [.2, .1]}))["status"] == "NOT_IDENTIFIED"
