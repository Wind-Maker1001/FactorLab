from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from sklearn.covariance import ledoit_wolf, oas

from factorlab.portfolio import (DenseRisk, OptimizationError, OptimizationInput,
    OptimizerConfig, PortfolioOptimizer, ReturnCalibration, RiskMetadata, StatisticalRisk, estimate_risk)


def frame(n=30, p=5, seed=2004):
    x = np.random.default_rng(seed).normal(0, .01, (n, p))
    return pd.DataFrame(x, index=pd.date_range("2025-01-01", periods=n),
                        columns=[f"S{i:03d}" for i in range(p)])


def input_for(risk, **kwargs):
    return OptimizationInput(symbols=risk.symbols, decision_time="2026-01-01", risk_model=risk, **kwargs)


def optimize(data, **kwargs):
    return PortfolioOptimizer(OptimizerConfig(**kwargs)).optimize(data)


@pytest.mark.parametrize("n,p", [(6, 12), (30, 5), (20, 1)])
@pytest.mark.parametrize("method", ["sample", "fixed", "ledoit_wolf", "oas", "pca"])
def test_estimators_psd_order_and_units(n, p, method):
    returns = frame(n, p)
    model = estimate_risk(returns, method=method, shrinkage=.3, factors=min(2, p))
    matrix = model.to_dense().to_numpy()
    assert np.linalg.eigvalsh(matrix).min() >= -1e-17
    assert model.metadata.observations == n
    assert model.metadata.ddof == (0 if method in {"ledoit_wolf", "oas"} else 1)
    permuted = estimate_risk(returns.iloc[:, ::-1], method=method, shrinkage=.3, factors=min(2, p))
    assert model.identity == permuted.identity
    scaled = estimate_risk(returns*10, method=method, shrinkage=.3, factors=min(2, p))
    np.testing.assert_allclose(scaled.to_dense(), matrix*100, rtol=1e-12, atol=1e-16)


@pytest.mark.parametrize("kind", ["high_correlation", "zero_column", "zero", "near_singular"])
@pytest.mark.parametrize("method", ["sample", "fixed", "ledoit_wolf", "oas", "pca"])
def test_degenerate_data(kind, method):
    returns = frame()
    if kind == "high_correlation":
        returns.iloc[:, 1:] = returns.iloc[:, [0]].to_numpy()+1e-10*returns.iloc[:, 1:].to_numpy()
    elif kind == "zero_column":
        returns.iloc[:, 0] = 0.
    elif kind == "zero":
        returns[:] = 0.
    else:
        returns.iloc[:, -1] = returns.iloc[:, 0]+returns.iloc[:, 1]+1e-12*returns.iloc[:, 2]
    model = estimate_risk(returns, method=method, shrinkage=.4, factors=2)
    assert np.isfinite(model.to_dense()).all().all()
    assert np.linalg.eigvalsh(model.to_dense()).min() >= -1e-17
    result = optimize(input_for(model), objective="equal")
    assert all(result.constraint_checks.values())


def test_lw_independent_outer_product_definition():
    x = np.array([[1., 2., 0.], [2., 1., 4.], [-1., 3., -2.], [0., -2., 1.], [4., 0., 3.]])
    returns = pd.DataFrame(x, index=pd.date_range("2025-01-01", periods=len(x)), columns=list("ABC"))
    centered = x-x.mean(axis=0)
    n, p = x.shape
    sample = centered.T @ centered/n
    target = np.trace(sample)/p*np.eye(p)
    beta = sum(np.sum((np.outer(row, row)-sample)**2) for row in centered)/n**2
    alpha = min(beta/np.sum((sample-target)**2), 1.)
    model = estimate_risk(returns, method="ledoit_wolf")
    assert model.metadata.shrinkage == pytest.approx(alpha)
    np.testing.assert_allclose(model.to_dense(), (1-alpha)*sample+alpha*target, atol=1e-14)
    reference, coefficient = ledoit_wolf(x)
    np.testing.assert_allclose(model.to_dense(), reference, atol=1e-14)
    assert coefficient == pytest.approx(alpha)


def test_oas_hand_matrix_and_finite_p_distinction():
    # Centered observations produce diag(8,2,0); not a spherical covariance.
    returns = pd.DataFrame([[4., 0., 0.], [-4., 0., 0.], [0., 2., 0.], [0., -2., 0.]],
        index=pd.date_range("2025-01-01", periods=4), columns=list("ABC"))
    s = np.diag([8., 2., 0.]); n, p = 4, 3
    trace2, trace_square = np.sum(s*s), np.trace(s)**2
    large_p = min((trace2+trace_square)/((n+1)*(trace2-trace_square/p)), 1.)
    finite_p = min(((1-2/p)*trace2+trace_square)/((n+1-2/p)*(trace2-trace_square/p)), 1.)
    qlib_bug = (1-2/p)*(trace2+trace_square)/((n+1-2/p)*(trace2+trace_square/p))
    model = estimate_risk(returns, method="oas")
    assert model.metadata.shrinkage == pytest.approx(large_p)
    assert abs(large_p-finite_p) > .01
    assert abs(large_p-qlib_bug) > .1
    np.testing.assert_allclose(model.to_dense(), (1-large_p)*s+large_p*np.trace(s)/p*np.eye(p))
    np.testing.assert_allclose(model.to_dense(), oas(returns.to_numpy())[0])
    assert model.metadata.version.endswith(":oas-large-p")


@pytest.mark.parametrize("method", ["sample", "fixed", "ledoit_wolf", "oas", "pca"])
def test_missing_contract(method):
    returns = frame()
    returns.iloc[0, 0] = np.nan
    returns.iloc[-1, 1] = np.nan
    with pytest.raises(OptimizationError, match="complete"):
        estimate_risk(returns, method=method, factors=2)
    model = estimate_risk(returns, method=method, missing="complete_rows", factors=2)
    reference = estimate_risk(returns.iloc[1:-1], method=method, factors=2)
    np.testing.assert_allclose(model.to_dense(), reference.to_dense())
    assert model.metadata.dropped_observations == 2
    assert model.metadata.observations == len(returns)-2
    assert model.metadata.training_end == str(pd.Timestamp(returns.index[-2], tz="UTC"))
    assert model.metadata.as_of == str(pd.Timestamp(returns.index[-1], tz="UTC"))
    returns.iloc[2, 0] = np.inf
    with pytest.raises(OptimizationError, match="infinity"):
        estimate_risk(returns, method=method, missing="complete_rows", factors=2)


def test_pca_residual_and_full_rank_reconstruction():
    returns = frame()
    model = estimate_risk(returns, method="pca", factors=2)
    centered = returns-returns.mean()
    b = model.loadings.to_numpy()
    residual = centered.to_numpy()-(centered.to_numpy() @ b) @ b.T
    np.testing.assert_allclose(model.residual_variance, np.sum(residual**2, axis=0)/(len(returns)-1), atol=1e-18)
    np.testing.assert_allclose(model.diagonal, returns.var(ddof=1), atol=1e-18)
    full = estimate_risk(returns, method="pca", factors=returns.shape[1])
    np.testing.assert_allclose(full.to_dense(), returns.cov(), atol=1e-18)
    vector = np.arange(5)/10
    np.testing.assert_allclose(model.matvec(vector), model.to_dense() @ vector, atol=1e-18)
    assert model.variance(vector) == pytest.approx(vector @ model.to_dense() @ vector)
    for factors in (0, 6, True, 1.5):
        with pytest.raises(OptimizationError):
            estimate_risk(returns, method="pca", factors=factors)


def test_structured_optimizer_never_densifies_and_gradient(monkeypatch):
    model = estimate_risk(frame(80, 12), method="pca", factors=3)
    dense = DenseRisk(model.to_dense(), model.metadata)
    wb = pd.Series(1/12, index=model.symbols)
    data = input_for(model, benchmark_weights=wb, benchmark_as_of="2025-03-21", benchmark_definition="synthetic fixture")
    expected = optimize(replace(data, risk_model=dense), objective="minimum_active_variance", max_weight=.2)
    monkeypatch.setattr(StatisticalRisk, "to_dense", lambda _: pytest.fail("unexpected dense conversion"))
    actual = optimize(data, objective="minimum_active_variance", max_weight=.2)
    np.testing.assert_allclose(actual.target_weights, expected.target_weights, atol=1e-7)
    assert actual.active_variance == pytest.approx(expected.active_variance, abs=1e-17)
    x = np.arange(12)*.01
    direction = np.arange(12)[::-1]*.02
    epsilon = 1e-5
    difference = (model.variance(x+epsilon*direction)-model.variance(x-epsilon*direction))/(2*epsilon)
    assert difference == pytest.approx(2*direction @ model.matvec(x), rel=1e-9)
    assert actual.parameters["risk_storage_bytes"] < dense.storage_bytes


def simple(**kwargs):
    covariance = pd.DataFrame(np.diag([1., 4.]), index=list("AB"), columns=list("AB"))
    return OptimizationInput(symbols=("A", "B"), decision_time="2026-01-05", covariance=covariance,
        covariance_as_of="2026-01-04", benchmark_weights=pd.Series({"A": .4, "B": .6}),
        benchmark_as_of="2026-01-04", benchmark_definition="synthetic benchmark", **kwargs)


def test_active_analytic_and_cash():
    result = optimize(simple(), objective="minimum_active_variance", periods_per_year=252)
    np.testing.assert_allclose(result.target_weights, [.4, .6], atol=1e-8)
    np.testing.assert_allclose(result.active_weights, 0., atol=1e-8)
    cash = optimize(simple(), objective="minimum_active_variance", investment=.5, periods_per_year=252)
    np.testing.assert_allclose(cash.target_weights, [0., .5], atol=1e-7)
    assert cash.cash_weight == .5
    assert cash.active_variance == pytest.approx(.2)
    assert cash.tracking_error == pytest.approx(np.sqrt(.2))
    assert cash.annualized_tracking_error == pytest.approx(np.sqrt(.2*252))


def test_active_expected_returns_calibration():
    data = simple(expected_returns=pd.Series({"A": .1, "B": 0.}),
        expected_return_definition="one-period arithmetic forecast")
    with pytest.raises(OptimizationError, match="calibration"):
        optimize(data, objective="active_mean_variance")
    data = replace(data, expected_return_calibration=ReturnCalibration("linear train-only regression", "2026-01-03", "daily", {"slope": .01}))
    result = optimize(data, objective="active_mean_variance")
    np.testing.assert_allclose(result.target_weights, [.42, .58], atol=1e-7)
    for calibration in (ReturnCalibration("", "2026-01-03", "daily"),
                        ReturnCalibration("linear", "2026-01-06", "daily"),
                        ReturnCalibration("linear", "2026-01-03", "monthly")):
        with pytest.raises(OptimizationError):
            optimize(replace(data, expected_return_calibration=calibration), objective="active_mean_variance")


def test_linear_exposures_industry_and_beta():
    data = simple(exposures=pd.DataFrame({"size": [-1., 2.], "sector": [1., 0.]}, index=list("AB")),
        exposures_as_of="2026-01-03", exposures_definition="synthetic standardized size and sector dummy",
        industries={"A": "tech", "B": "other"})
    result = optimize(data, objective="minimum_variance", exposure_bounds={"size": (.5, 1.)},
        active_exposure_bounds={"sector": (-.05, .05)}, industry_deviation={"tech": .05}, beta_bounds=(.9, 1.1))
    assert result.target_weights["A"] == pytest.approx(.45, abs=1e-7)
    assert result.active_exposures["sector"] == pytest.approx(.05)
    assert .9 <= result.beta <= 1.1
    expected_beta = (data.covariance @ data.benchmark_weights)/(data.benchmark_weights @ data.covariance @ data.benchmark_weights)
    assert result.beta == pytest.approx(result.target_weights @ expected_beta)
    conflict = {"size": (1.8, 2.)}
    with pytest.raises(OptimizationError) as exc:
        optimize(data, exposure_bounds=conflict, active_exposure_bounds={"sector": (0., 0.)})
    assert exc.value.status == "infeasible"
    assert "exposure:size:upper" in exc.value.diagnostics["constraints"]


def test_benchmark_only_and_off_benchmark_assets():
    covariance = pd.DataFrame(np.diag([1., 2., 3.]), index=list("ABC"), columns=list("ABC"))
    data = replace(simple(), covariance=covariance, benchmark_weights=pd.Series({"A": .5, "C": .5}))
    result = optimize(data, objective="minimum_active_variance")
    np.testing.assert_allclose(result.target_weights, [5/6, 1/6], atol=1e-7)
    assert result.active_weights["C"] == -.5
    assert result.active_weights["B"] == pytest.approx(1/6)
    assert result.active_variance == pytest.approx(11/12)
    with pytest.raises(OptimizationError) as exc:
        optimize(data, benchmark_weight_deviation=.1)
    assert exc.value.status == "infeasible"
    with pytest.raises(OptimizationError, match="union"):
        optimize(replace(data, covariance=covariance.loc[list("AB"), list("AB")]))


def test_locked_holdings_exit_turnover_and_no_relaxation():
    data = simple(previous_weights=pd.Series({"A": .3, "B": .5, "X": .2}), locked_weights=pd.Series({"B": .5}))
    result = optimize(data, objective="minimum_active_variance", turnover_limit=.4)
    np.testing.assert_allclose(result.target_weights, [.5, .5], atol=1e-8)
    assert result.turnover == pytest.approx(.4)
    with pytest.raises(OptimizationError) as exc:
        optimize(data, turnover_limit=.39)
    assert exc.value.status == "infeasible"
    with pytest.raises(OptimizationError) as exc:
        optimize(replace(data, locked_weights=pd.Series({"X": .2})))
    assert exc.value.status == "infeasible"
    with pytest.raises(OptimizationError, match="actual previous"):
        optimize(replace(data, previous_weights=None))
    with pytest.raises(OptimizationError, match="differs"):
        optimize(replace(data, locked_weights=pd.Series({"B": .4})))
    with pytest.raises(OptimizationError) as exc:
        optimize(data, max_weight=.4)
    assert exc.value.status == "infeasible"


def test_tracking_error_original_constraint_and_failure():
    result = optimize(simple(), tracking_error_limit=.1)
    expected = .4+.1/np.sqrt(5)
    assert result.target_weights["A"] == pytest.approx(expected, abs=1e-7)
    assert result.tracking_error == pytest.approx(.1, abs=1e-8)
    with pytest.raises(OptimizationError) as exc:
        optimize(simple(), investment=.5, tracking_error_limit=.1)
    assert exc.value.status == "infeasible"
    assert exc.value.diagnostics["minimum_tracking_error"] == pytest.approx(np.sqrt(.2), abs=1e-7)
    with pytest.raises(OptimizationError) as exc:
        optimize(simple(), max_iterations=1, tracking_error_limit=.1)
    assert exc.value.status == "solver_failed"
    with pytest.raises(OptimizationError) as exc:
        optimize(simple(), objective="equal", tracking_error_limit=.01)
    assert exc.value.status == "infeasible"


@pytest.mark.parametrize("change", [dict(benchmark_as_of="2026-01-06"), dict(benchmark_definition=None),
    dict(exposures=pd.DataFrame({"x": [1., 2.]}, index=list("AB"))),
    dict(betas=pd.Series({"A": 1., "B": 2.})), dict(benchmark_weights=pd.Series({"A": 2.}))])
def test_provenance_inputs_fail_fast(change):
    with pytest.raises(OptimizationError):
        optimize(replace(simple(), **change))


def test_risk_time_and_invalid_components():
    returns = frame()
    with pytest.raises(OptimizationError, match="future"):
        estimate_risk(returns, as_of="2025-01-02")
    model = estimate_risk(returns, method="pca", factors=2)
    with pytest.raises(OptimizationError, match="period"):
        optimize(input_for(model), return_period="monthly")
    with pytest.raises(OptimizationError, match="as_of"):
        optimize(replace(input_for(model), decision_time="2025-01-01"))
    with pytest.raises(OptimizationError, match="nonnegative"):
        StatisticalRisk(model.loadings, model.factor_covariance, -model.residual_variance, model.metadata)
    with pytest.raises(OptimizationError, match="positive semidefinite"):
        StatisticalRisk(model.loadings, -model.factor_covariance, model.residual_variance, model.metadata)
    with pytest.raises(OptimizationError, match="positive benchmark variance"):
        optimize(replace(simple(), covariance=simple().covariance*0), beta_bounds=(.9, 1.1))
