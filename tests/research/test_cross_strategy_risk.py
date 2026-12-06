import numpy as np
import pandas as pd
import pytest

from factorlab.portfolio.risk import DenseRisk, RiskMetadata, StatisticalRisk
from factorlab.research.cross_strategy.contracts import (
    AccountEquity, StrategyIdentity, StrategyInput, align_returns,
    attributed_capital_returns, independent_account_returns, strict_history, unique_account_equity,
)
from factorlab.research.cross_strategy.diagnostics import (
    aggregate_exposures, diagnose_returns, volatility_contributions,
)


def strategy(name="a", values=(.01, -.02, .03), **kwargs):
    dates = pd.date_range("2024-01-01", periods=len(values))
    return StrategyInput(StrategyIdentity(name, "1"), "account", "USD", "XNYS", "daily",
                         pd.Series(values, index=dates), pd.Series(dates, index=dates), **kwargs)


def account(shared=False):
    dates = pd.date_range("2024-01-01", periods=3)
    return AccountEquity("account", "pool", "USD", pd.Series([100., 160., 144.], index=dates),
                         pd.Series([0., 50., 0.], index=dates), pd.Series(dates, index=dates), shared)


def test_euler_independent_formula_negative_contribution():
    covariance = pd.DataFrame([[.04, -.018], [-.018, .01]], index=["a", "b"], columns=["a", "b"])
    risk = DenseRisk(covariance, RiskMetadata("2024-01-01"))
    weights = pd.Series({"b": .1, "a": .9})
    result = volatility_contributions(risk, weights)
    expected_variance = .9**2 * .04 + 2*.9*.1*(-.018) + .1**2*.01
    expected_sigma = expected_variance**.5
    assert result.volatility == pytest.approx(expected_sigma)
    assert result.component["b"] == pytest.approx(.1 * (-.018*.9 + .01*.1)/expected_sigma)
    assert result.component["b"] < 0
    assert result.component.sum() == pytest.approx(expected_sigma)
    assert result.percent.sum() == pytest.approx(1)


def test_singular_zero_risk_is_undefined_not_zero_contribution():
    covariance = pd.DataFrame([[1., -1.], [-1., 1.]], index=["a", "b"], columns=["a", "b"])
    result = volatility_contributions(DenseRisk(covariance, RiskMetadata("2024-01-01")),
                                      pd.Series({"a": .5, "b": .5}))
    assert result.volatility == 0
    assert result.status == "UNDEFINED_ZERO_VOLATILITY"
    assert result.percent.isna().all()
    assert result.component.isna().all()


def test_statistical_operator_never_materializes_dense(monkeypatch):
    risk = StatisticalRisk(pd.DataFrame({"PC1": [1., 2.]}, index=["a", "b"]),
                           pd.DataFrame([[.01]], index=["PC1"], columns=["PC1"]),
                           pd.Series({"a": .002, "b": .003}), RiskMetadata("2024-01-01"))
    monkeypatch.setattr(risk, "to_dense", lambda: pytest.fail("must use operator"))
    result = volatility_contributions(risk, pd.Series({"a": .4, "b": .6}))
    expected = (.01*(.4+2*.6)**2 + .002*.4**2 + .003*.6**2)**.5
    assert result.volatility == pytest.approx(expected)
    assert result.component.sum() == pytest.approx(expected)


def test_missing_and_failed_strategies_preserved():
    a = strategy()
    b = strategy("b", (.01, np.nan, .02), evidence_status="FAILED")
    panel = align_returns([a, b])
    assert panel.status == "UNAVAILABLE"
    assert list(panel.returns) == ["a@1", "b@1"]
    assert len(panel.returns) == 3
    assert np.isnan(panel.returns.iloc[1, 1])
    assert "FAILED" in panel.statuses["b@1"]
    assert diagnose_returns(panel, pd.Series({"a@1": .5, "b@1": .5}))["status"] == "DATA_LIMITED"


def test_strict_available_history_not_just_observation_dates():
    a = strategy()
    a.available_at.iloc[1] = pd.Timestamp("2024-01-04")
    panel = strict_history(align_returns([a]), "2024-01-03")
    assert list(panel.returns.index) == [pd.Timestamp("2024-01-01")]
    assert panel.status == "DATA_LIMITED"


def test_currency_calendar_and_return_definition_not_silently_mixed():
    a = strategy()
    b = strategy("b")
    from dataclasses import replace
    for changes in ({"currency": "USDT"}, {"calendar": "24/7"}, {"return_definition": "gross"}):
        panel = align_returns([a, replace(b, **changes)])
        assert panel.status == "UNAVAILABLE"
        assert len(panel.returns.columns) == 2


def test_external_flows_shared_equity_and_duplicate_pool():
    a = account()
    result = independent_account_returns(strategy(), a)
    assert result.iloc[1] == pytest.approx(.1)
    assert result.iloc[2] == pytest.approx(-.1)
    with pytest.raises(ValueError, match="shared equity"):
        independent_account_returns(strategy(), account(True))
    with pytest.raises(ValueError, match="duplicate"):
        unique_account_equity([a, a])
    from dataclasses import replace
    with pytest.raises(ValueError, match="double counted"):
        unique_account_equity([a, replace(a, account_id="other")])


def test_attributed_actual_capital_returns_do_not_manufacture_shared_nav():
    a = account(True)
    dates = a.equity.index
    s = strategy(attributed_pnl=pd.Series([2., -1., 3.], index=dates),
                 capital_employed=pd.Series([20., 25., 30.], index=dates))
    np.testing.assert_allclose(attributed_capital_returns(s, a), [.1, -.04, .1])
    with pytest.raises(ValueError, match="attributed net"):
        attributed_capital_returns(strategy(), a)


def test_actual_asset_netting_gross_and_economic_dimensions():
    def positions(q):
        return pd.DataFrame({"timestamp": [pd.Timestamp("2024-01-03")], "asset": ["X"],
                             "quantity": [q], "price": [10.], "multiplier": [1.], "currency": ["USD"],
                             "available_at": [pd.Timestamp("2024-01-03")]})
    a = strategy(actual_positions=positions(10), target_weights=pd.DataFrame({"X": [999.]}))
    b = strategy("b", actual_positions=positions(-7))
    result = aggregate_exposures([a, b], [account(True)], at="2024-01-03",
                                 asset_metadata=pd.DataFrame({"sector": ["Tech"], "market": ["US"]}, index=["X"]),
                                 economic_loadings=pd.DataFrame({"market_beta": [1.2]}, index=["X"]),
                                 asset_metadata_as_of="2024-01-02", economic_loadings_as_of="2024-01-02")
    assert result["equity"] == 144
    assert result["asset_net"]["X"] == 30
    assert result["asset_gross"]["X"] == 170
    assert result["gross_exposure"] == pytest.approx(170/144)
    assert result["sector_net"]["Tech"] == 30
    assert result["economic_factor_exposure"]["market_beta"] == pytest.approx(36/144)
    assert result["economic_factor_status"] == "QUALIFIED"


def test_target_positions_never_substitute_missing_actual():
    result = aggregate_exposures([strategy(target_weights=pd.DataFrame({"X": [1.]}))],
                                 [account()], at="2024-01-03")
    assert result["status"] == "DATA_LIMITED"
    assert "asset_net" not in result


def test_empirical_tails_correlation_drawdown_independent_numbers():
    a = strategy(values=(-.1, .05, -.2, .1))
    b = strategy("b", values=(-.05, .1, -.1, .05))
    result = diagnose_returns(align_returns([a, b]), pd.Series({"a@1": .5, "b@1": .5}),
                              rolling_window=5, confidence=.5)
    # Portfolio returns [-.075, .075, -.15, .075]; worst half mean = .1125.
    assert result["cvar"] == pytest.approx(.1125)
    assert result["var"] == pytest.approx(0.)
    assert result["all_loss_probability"] == .5
    assert result["common_loss_probability"].loc["a@1", "b@1"] == .5
    assert result["maximum_drawdown"] == pytest.approx(.925*1.075*.85-1)
    assert result["rolling_status"] == "DATA_LIMITED"
    assert result["strategy_concentration_hhi"] == .5


def test_future_economic_loadings_rejected_before_aggregation():
    with pytest.raises(ValueError, match='available as-of'):
        aggregate_exposures([strategy()], [account()], at='2024-01-03',
            economic_loadings=pd.DataFrame({'beta': [1.]}, index=['X']),
            economic_loadings_as_of='2024-01-04')
