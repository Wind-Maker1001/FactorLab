"""Original-mandate validation and independent optional-backend numerics."""
import numpy as np
import pandas as pd
import pytest
from scipy.optimize import linprog

from factorlab.portfolio._contracts import OptimizationError
from factorlab.portfolio.optimizer import OptimizationInput, OptimizerConfig, PortfolioOptimizer


def panel():
    # Orthogonal, centered observations give diagonal sample covariance.
    values = np.array([[1, 1], [1, -1], [-1, 1], [-1, -1]], dtype=float)*[.01, .02]
    return pd.DataFrame(np.tile(values, (20, 1)), index=pd.date_range("2020-01-01", periods=80), columns=["a", "b"])


def data():
    return OptimizationInput(("b", "a"), "2021-01-01", returns=panel())


@pytest.mark.parametrize("weights", [[.4, .4], [.6, .4], [np.nan, .5], [-.1, 1.1]])
def test_raw_backend_output_is_never_repaired(monkeypatch, weights):
    import factorlab.portfolio.skfolio_backend as backend
    monkeypatch.setattr(backend, "solve", lambda *args: (np.array(weights), {}))
    config = OptimizerConfig(objective="risk_parity", max_weight=.55)
    with pytest.raises(OptimizationError, match="returned weights violate constraints"):
        PortfolioOptimizer(config).optimize(data())


def test_backend_output_uses_original_turnover_and_exposure_validator(monkeypatch):
    import factorlab.portfolio.skfolio_backend as backend
    monkeypatch.setattr(backend, "solve", lambda *args: (np.array([.8, .2]), {}))
    d = data()
    d = OptimizationInput(d.symbols, d.decision_time, returns=d.returns,
        previous_weights=pd.Series({"a": .5, "b": .5}), industries={"a": "x", "b": "y"})
    with pytest.raises(OptimizationError, match="returned weights violate constraints"):
        PortfolioOptimizer(OptimizerConfig(objective="risk_parity", turnover_limit=.1,
            industry_bounds={"x": (0, .6)})).optimize(d)


@pytest.mark.parametrize("config", [
    OptimizerConfig(objective="hrp", industry_bounds={"x": (0, .7)}),
    OptimizerConfig(objective="risk_parity", shrinkage=.1),
    OptimizerConfig(objective="risk_budgeting", risk_budget={"a": 0, "b": 1}),
    OptimizerConfig(objective="risk_budgeting", risk_budget={"a": .4, "b": .4}),
    OptimizerConfig(objective="cvar", cvar_beta=1),
])
def test_unsupported_or_invalid_problem_is_explicit(config):
    d = data()
    d = OptimizationInput(d.symbols, d.decision_time, returns=d.returns, industries={"a": "x", "b": "y"})
    with pytest.raises(OptimizationError):
        PortfolioOptimizer(config).optimize(d)


def test_upstream_exception_is_not_replaced_with_a_portfolio(monkeypatch):
    import sys
    from types import ModuleType
    from factorlab.portfolio.skfolio_backend import solve

    class Estimator:
        def __init__(self, **kwargs):
            assert kwargs["fallback"] is None
            assert kwargs["raise_on_failure"] is True

        def fit(self, returns):
            raise RuntimeError("deliberate solver failure")

    modules = {name: ModuleType(name) for name in
        ["skfolio", "skfolio.moments", "skfolio.optimization", "skfolio.prior"]}
    modules["skfolio"].RiskMeasure = type("RiskMeasure", (), {"CVAR": "cvar"})
    modules["skfolio.moments"].EmpiricalCovariance = lambda **kwargs: kwargs
    modules["skfolio.prior"].EmpiricalPrior = lambda **kwargs: kwargs
    for name in ("HierarchicalRiskParity", "MeanRisk", "RiskBudgeting"):
        setattr(modules["skfolio.optimization"], name, Estimator)
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    with pytest.raises(OptimizationError, match="deliberate solver failure") as error:
        solve(OptimizerConfig(objective="risk_parity"), panel(), np.zeros(2), np.ones(2),
              np.empty((0, 2)), np.empty(0), [], None, 0.)
    assert error.value.status == "solver_failed"


def test_upstream_risk_parity_matches_diagonal_analytic_solution():
    pytest.importorskip("skfolio")
    result = PortfolioOptimizer(OptimizerConfig(objective="risk_parity", investment=.8)).optimize(data())
    np.testing.assert_allclose(result.target_weights, [.8*2/3, .8/3], atol=2e-6)
    assert all(result.constraint_checks.values())


def test_upstream_risk_budget_matches_euler_contributions():
    pytest.importorskip("skfolio")
    result = PortfolioOptimizer(OptimizerConfig(objective="risk_budgeting", risk_budget={"a": .8, "b": .2})).optimize(data())
    w = result.target_weights.to_numpy()
    covariance = panel().cov().to_numpy()
    contributions = w*(covariance@w)
    np.testing.assert_allclose(contributions/contributions.sum(), [.8, .2], atol=2e-6)


def test_upstream_cvar_matches_independent_epigraph_lp():
    pytest.importorskip("skfolio")
    rng = np.random.default_rng(123)
    frame = pd.DataFrame(rng.normal(size=(90, 2))*[.01, .02], index=pd.date_range("2020-01-01", periods=90), columns=["a", "b"])
    beta = .8
    result = PortfolioOptimizer(OptimizerConfig(objective="cvar", cvar_beta=beta)).optimize(
        OptimizationInput(("a", "b"), "2021-01-01", returns=frame))
    m, n = frame.shape
    costs = np.r_[np.zeros(n), 1., np.full(m, 1/(m*(1-beta))) ]
    inequalities = np.c_[-frame.to_numpy(), -np.ones(m), -np.eye(m)]
    lp = linprog(costs, A_ub=inequalities, b_ub=np.zeros(m),
        A_eq=np.r_[np.ones(n), np.zeros(m+1)][None], b_eq=[1.],
        bounds=[(0, 1)]*n+[(None, None)]+[(0, None)]*m, method="highs")
    assert lp.success
    losses = -frame.to_numpy()@result.target_weights.to_numpy()
    threshold = np.quantile(losses, beta)
    cvar = threshold+np.maximum(losses-threshold, 0).mean()/(1-beta)
    assert abs(cvar-lp.fun) < 1e-7


def test_upstream_hrp_two_asset_inverse_variance():
    pytest.importorskip("skfolio")
    result = PortfolioOptimizer(OptimizerConfig(objective="hrp")).optimize(data())
    np.testing.assert_allclose(result.target_weights, [.8, .2], atol=1e-7)
