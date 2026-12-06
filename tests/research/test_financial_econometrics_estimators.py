"""Independent numerical references for the financial econometrics contract."""
from dataclasses import replace
import json
import numpy as np
import pandas as pd
import pytest
from factorlab.metrics.robustness import RobustnessOptions
from factorlab.research.financial_econometrics import (
    EconometricDesign, fit_fama_macbeth, fit_ols, fit_panel, prepare_sample, rolling_ols,
)


def design_for(frame, **kwargs):
    return EconometricDesign(y="y", x=("x",), calendar=tuple(pd.DatetimeIndex(frame.time.unique()).sort_values().astype(str)),
        identity={"source": "controlled_numeric_fixture_v1"}, units={"y": "return", "x": "unit"}, currency="USD", **kwargs)


def series_fixture():
    x = np.array([-2., -1., 0., 1., 2., 3., 4., 5.])
    return pd.DataFrame({"time": pd.date_range("2024-01-01", periods=len(x)), "x": x,
        "y": 1.5 + 2 * x + np.array([.2, -.3, .1, .4, -.1, -.4, .2, -.1])})


def numeric_ols(frame):
    x = np.column_stack([np.ones(len(frame)), frame.x])
    bread = np.linalg.inv(x.T @ x)
    beta = bread @ x.T @ frame.y.to_numpy()
    residual = frame.y.to_numpy() - x @ beta
    return x, bread, beta, residual


def test_ols_hc0_independent_sandwich_and_json():
    frame = series_fixture()
    x, bread, beta, residual = numeric_ols(frame)
    expected = bread @ (x.T @ np.diag(residual ** 2) @ x) @ bread
    result = fit_ols(frame, design_for(frame), covariance="HC0")
    np.testing.assert_allclose([result["coefficients"][n]["estimate"] for n in ("const", "x")], beta)
    np.testing.assert_allclose(result["covariance"], expected)
    np.testing.assert_allclose([result["coefficients"][n]["standard_error"] for n in ("const", "x")], np.sqrt(np.diag(expected)))
    json.dumps(result, allow_nan=False)


def test_hac_keeps_missing_calendar_slots():
    full = series_fixture()
    design = design_for(full)
    frame = full.drop(index=[2, 5])
    x, bread, _, residual = numeric_ols(frame)
    score = np.zeros((len(full), 2))
    score[frame.index] = x * residual[:, None]
    meat = score.T @ score
    for lag in (1, 2):
        cross = score[lag:].T @ score[:-lag]
        meat += (1 - lag / 3) * (cross + cross.T)
    result = fit_ols(frame, design, covariance="HAC", hac_lags=2)
    np.testing.assert_allclose(result["covariance"], bread @ meat @ bread)
    assert result["diagnostics"]["serial_diagnostic_status"] == "GAPPED_CALENDAR_NO_ADJACENCY_COMPRESSION"


@pytest.mark.parametrize('invalid', ['empty_source', 'availability_before_window_end', 'missing_decision'])
def test_estimated_beta_rejects_incoherent_information_chain(invalid):
    frame = series_fixture().assign(entity='A', start='2023-01-01', end='2023-12-01',
        known='2023-12-02', decision='2024-01-01')
    source = 'frozen-first-pass'
    if invalid == 'empty_source':
        source = ''
    elif invalid == 'availability_before_window_end':
        frame['known'] = '2023-11-30'
    else:
        frame['decision'] = None
    design = design_for(frame, decision_time='decision', beta_provenance={'x':dict(
        source_identity=source, window_start='start', window_end='end', available_at='known')})
    with pytest.raises(ValueError, match='source identity|historical'):
        fit_fama_macbeth(frame, design, regressor_kind='estimated_beta')


def test_forward_outcomes_are_isolated_by_estimation_cutoff():
    frame = series_fixture()
    frame['label_known'] = pd.to_datetime(frame.time, utc=True) + pd.Timedelta(days=2)
    design = design_for(frame, outcome_available_at='label_known', estimation_as_of='2024-01-07T00:00:00Z')
    original = fit_ols(frame, design)
    frame.loc[frame.label_known > pd.Timestamp(design.estimation_as_of), 'y'] = 1e10
    changed = fit_ols(frame, design)
    assert changed['coefficients'] == original['coefficients']
    assert changed['sample']['observations'] == 5
    rolling = rolling_ols(frame, replace(design, estimation_as_of=None), window=5)
    assert pd.Timestamp(rolling['windows'][0]['available_at']) > pd.Timestamp(rolling['windows'][0]['window_end'])


def test_robust_coefficient_inference_does_not_claim_calibrated_cusum():
    frame = series_fixture()
    result = fit_ols(frame, design_for(frame), covariance='HC1')
    assert result['diagnostics']['cusum_p_value'] is None
    assert result['diagnostics']['cusum_critical_values'] is None
    assert result['coefficients']['x']['standard_error'] > 0


def test_rank_deficient_fit_is_explicit_failure():
    frame = series_fixture().assign(x=1.)
    result = fit_ols(frame, design_for(frame))
    assert result["status"] == "FAILED"
    assert result["failures"] == ["RANK_DEFICIENT"]
    assert result["coefficients"] == {}


def test_prediction_excludes_future_regressors_without_promoting_pit():
    frame = series_fixture()
    frame["decision"] = frame.time
    frame["known"] = frame.time - pd.Timedelta(days=1)
    frame.loc[2, "known"] = frame.loc[2, "time"] + pd.Timedelta(days=1)
    design = design_for(frame, purpose="prediction", decision_time="decision", availability={"x": "known"})
    accepted, sample = prepare_sample(frame, design)
    assert len(accepted) == 7
    assert sample["exclusions"][0]["reasons"] == ["unavailable_at_decision:x"]
    assert fit_ols(frame, design)["design"]["point_in_time"] == "unverified"
    with pytest.raises(ValueError, match="every regressor"):
        replace(design, availability={})


def test_rolling_calendar_windows_do_not_expand_to_fill_missing_rows():
    frame = series_fixture()
    design = design_for(frame)
    frame = frame.drop(index=3)
    result = rolling_ols(frame, design, window=5, min_observations=5)
    assert len(result["windows"]) == 4
    assert all(row["status"] == "FAILED" for row in result["windows"])
    assert result["windows"][0]["design"]["windows"]["rolling"]["start"].startswith("2024-01-01")


def panel_fixture():
    rng = np.random.default_rng(781)
    rows = []
    for entity in range(8):
        for time in range(10):
            if (entity + time) % 7 == 0:
                continue
            x = rng.normal()
            rows.append((str(entity), pd.Timestamp("2024-01-01") + pd.Timedelta(days=time), x,
                .7 * x + entity * .4 + np.sin(time) + rng.normal(scale=.1)))
    return pd.DataFrame(rows, columns=["entity", "time", "x", "y"])


@pytest.mark.parametrize("effects", ["pooled", "entity", "time", "twoway"])
def test_panel_fixed_effects_against_dummy_projection(effects):
    frame = panel_fixture()
    result = fit_panel(frame, design_for(frame), effects=effects, cluster="none")
    controls = [np.ones((len(frame), 1))]
    if effects in {"entity", "twoway"}:
        controls.append(pd.get_dummies(frame.entity, drop_first=True).to_numpy(dtype=float))
    if effects in {"time", "twoway"}:
        controls.append(pd.get_dummies(frame.time, drop_first=True).to_numpy(dtype=float))
    matrix = np.column_stack([frame.x.to_numpy(), *controls])
    expected = np.linalg.solve(matrix.T @ matrix, matrix.T @ frame.y)
    assert result["coefficients"]["x"]["estimate"] == pytest.approx(expected[0], abs=1e-11)
    assert result["sample"]["observations"] == len(frame)


def test_entity_cluster_covariance_matches_cluster_score_reference():
    frame = panel_fixture().sort_values(["entity", "time"])
    result = fit_panel(frame, design_for(frame), effects="pooled", cluster="entity", min_clusters=2)
    x, bread, _, residual = numeric_ols(frame)
    scores = x * residual[:, None]
    grouped = pd.DataFrame(scores).groupby(frame.entity.to_numpy()).sum().to_numpy()
    # linearmodels debiased=True, group_debias=False default.
    expected = bread @ (grouped.T @ grouped) @ bread * len(frame) / (len(frame) - 2)
    np.testing.assert_allclose(result["covariance"], expected, rtol=1e-10, atol=1e-12)


def test_few_clusters_suppress_all_inference_but_retain_estimates():
    frame = panel_fixture()
    result = fit_panel(frame, design_for(frame), effects="twoway", cluster="twoway", min_clusters=30)
    assert result["status"] == "INFERENCE_SUPPRESSED"
    assert result["covariance"] is None
    assert result["coefficients"]["x"]["estimate"] is not None
    assert result["coefficients"]["x"]["standard_error"] is None
    assert set(result["qualification_reasons"]) >= {"FEW_CLUSTERS:entity", "FEW_CLUSTERS:time"}


@pytest.mark.parametrize('effects', ['entity', 'time', 'twoway'])
def test_effect_invariant_regressor_is_reported_absorbed(effects):
    frame = panel_fixture()
    frame['z'] = frame.entity.astype(float) if effects != 'time' else frame.time.dt.day.astype(float)
    design = replace(design_for(frame), x=("x", "z"), units={"y": "return", "x": "unit", "z": "unit"})
    with pytest.warns(Warning, match="absorbed"):
        result = fit_panel(frame, design, effects=effects, cluster="none")
    assert "z" in result["absorbed"]
    assert "z" not in result["coefficients"]


def test_fama_macbeth_calendar_failures_and_independent_hac():
    rng = np.random.default_rng(11)
    rows = []
    slopes = np.array([.2, .5, .1, -.1, .6, .3, .8, .2])
    for day, slope in enumerate(slopes):
        for entity, x in enumerate([-2., -1., 0., 1., 2.]):
            rows.append((str(entity), pd.Timestamp("2024-01-01") + pd.Timedelta(days=day), x, .4 + slope * x + rng.normal(scale=.01)))
    frame = pd.DataFrame(rows, columns=["entity", "time", "x", "y"])
    design = design_for(frame)
    frame = frame.loc[frame.time != pd.Timestamp("2024-01-04")]
    options = RobustnessOptions(hac_lags=1, bootstrap_block_days=1, bootstrap_repetitions=100,
        min_valid_days=3, min_coverage=.5, holding_days=1)
    result = fit_fama_macbeth(frame, design, options=options)
    values = np.array([row.get("coefficients", {}).get("x", np.nan) for row in result["periods"]])
    mean = np.nanmean(values)
    residual = np.where(np.isfinite(values), values - mean, 0)
    variance = (residual @ residual + residual[1:] @ residual[:-1]) / np.isfinite(values).sum() ** 2
    assert result["coefficients"]["x"]["mean"] == pytest.approx(mean)
    assert result["coefficients"]["x"]["hac_standard_error"] == pytest.approx(np.sqrt(variance))
    assert result["periods"][3]["status"] == "INSUFFICIENT_RESIDUAL_DF"
    json.dumps(result, allow_nan=False)


def test_estimated_beta_requires_historical_provenance():
    frame = panel_fixture()
    with pytest.raises(ValueError, match="provenance"):
        fit_fama_macbeth(frame, design_for(frame), regressor_kind="estimated_beta")
    frame["start"] = frame.time - pd.Timedelta(days=20)
    frame["end"] = frame.time + pd.Timedelta(days=1)
    frame["known"] = frame.time
    design = design_for(frame, beta_provenance={"x": {"source_identity": "frozen_first_stage", "window_start": "start", "window_end": "end", "available_at": "known"}})
    with pytest.raises(ValueError, match="historical"):
        fit_fama_macbeth(frame, design, regressor_kind="estimated_beta")
