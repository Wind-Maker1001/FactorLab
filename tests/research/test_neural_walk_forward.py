"""Neural candidates share the train-only walk-forward lifecycle."""

import numpy as np
import pandas as pd
import pytest

from factorlab.models.factory import FeatureRef, ModelSpec
from factorlab.validation.splitter import ExpandingWalkForwardSplitter
from factorlab.validation.walk_forward import WalkForwardRunner, WalkForwardRunError


def _source():
    calendar = pd.bdate_range("2019-12-16", "2020-05-29")
    rows = []
    for position, date in enumerate(calendar):
        for symbol in range(3):
            rows.append(dict(date=date, symbol=str(symbol),
                signal=float(symbol) + np.sin(position / 7),
                target=float(symbol) / 100,
                entry_date=calendar[position + 1] if position + 2 < len(calendar) else pd.NaT,
                exit_date=calendar[position + 2] if position + 2 < len(calendar) else pd.NaT))
    source = pd.DataFrame(rows)
    source.loc[(source.symbol == "1") & (source.date == calendar[10]), "signal"] = np.nan
    return calendar, source


def _runner(kind):
    parameters = dict(max_epochs=2, batch_size=64, dropout=0.0, device="cpu")
    if kind == "mlp":
        parameters.update(hidden_layers=(4,))
    else:
        parameters.update(hidden_size=4, sequence_length=4)
    spec = ModelSpec(kind, "neural-v1", parameters,
                     (FeatureRef.legacy("signal"),), 7, 1, "research_v2")
    return WalkForwardRunner(ExpandingWalkForwardSplitter(
        initial_train_months=1, validation_months=1, test_months=1,
        step_months=1, purge_days=2, embargo_days=0),
        model_name=kind, model_specs=[spec], feature_names=["signal"],
        target_col="target", early_stopping_rounds=1, top_k=1)


@pytest.mark.parametrize("kind", ["mlp", "gru"])
def test_cpu_neural_walk_forward_uses_shared_diagnostics(kind):
    pytest.importorskip("torch")
    calendar, source = _source()
    frame = source.loc[source.date >= "2020-01-01"].copy()
    result = _runner(kind).run(frame, calendar=calendar,
        history_source=source, history_calendar=calendar)
    assert not result.predictions.empty
    assert np.isfinite(result.predictions.score).all()
    assert set(result.diagnostic_audit.stage) == {
        "TRAIN_IN_SAMPLE", "VALIDATION_SELECTION", "HISTORICAL_TEST"}
    assert (result.fold_summary.fit_scope == "train_only").all()
    assert result.coefficients.empty
    assert result.feature_importance.empty
    assert len(result.validation_metrics) == len(result.fold_summary)
    assert not result.predictions.duplicated(["date", "symbol"]).any()


def test_gru_history_uses_original_source_and_hashes_consumed_prefix():
    pytest.importorskip("torch")
    calendar, source = _source()
    frame = source.loc[source.date >= "2020-01-01"].copy()
    first = _runner("gru").run(frame, calendar=calendar,
        history_source=source, history_calendar=calendar)
    changed = source.copy()
    changed.loc[changed.date == "2019-12-31", "signal"] += 0.01
    second = _runner("gru").run(frame, calendar=calendar,
        history_source=changed, history_calendar=calendar)
    assert first.diagnostic_audit.iloc[0].fit_source_sha256 != second.diagnostic_audit.iloc[0].fit_source_sha256


def test_sequence_sampling_retains_non_endpoint_history_and_missing_mask():
    pytest.importorskip("torch")
    from types import SimpleNamespace
    calendar, source = _source()
    runner = _runner("gru")
    runner._history_calendar = calendar
    endpoint = source.loc[(source.date == calendar[11]) & (source.symbol == "1")]
    model = SimpleNamespace(_wfo_spec=runner.model_specs[0])
    runner._history_source = source
    dense = runner._model_input(model, endpoint, "train")
    class PartitionHistory:
        def read_dates(self, dates):
            return source.loc[source.date.isin(dates)].copy()
    runner._history_source = PartitionHistory()
    partitioned = runner._model_input(model, endpoint, "train")
    np.testing.assert_equal(dense.values, partitioned.values)
    np.testing.assert_array_equal(dense.mask, partitioned.mask)
    np.testing.assert_array_equal(dense.history_dates, partitioned.history_dates)
    assert dense.role == "train"
    assert dense.keys.equals(pd.MultiIndex.from_frame(endpoint[["date", "symbol"]]))
    assert not dense.mask[0, -2, 0]
    assert np.isnan(dense.values[0, -2, 0])
    assert dense.mask[0, -3, 0]
    changed_mask = type(dense)(dense.values, ~dense.mask, dense.keys, dense.history_dates, dense.role)
    assert runner._input_sha256(dense) != runner._input_sha256(changed_mask)


@pytest.mark.parametrize("kind", ["mlp", "gru"])
def test_future_and_test_labels_cannot_change_first_fold_training(kind):
    pytest.importorskip("torch")
    calendar, source = _source()
    frame = source.loc[source.date >= "2020-01-01"].copy()
    first = _runner(kind).run(frame, calendar=calendar,
        history_source=source, history_calendar=calendar)
    boundary = first.predictions.loc[first.predictions.fold.eq(0), "date"].min()
    changed = source.copy()
    changed.loc[changed.date >= boundary, "target"] += 0.05
    # Future labels may alter later fold fits, never the already frozen first fold.
    altered_frame = changed.loc[changed.date >= "2020-01-01"].copy()
    second = _runner(kind).run(altered_frame, calendar=calendar,
        history_source=changed, history_calendar=calendar)
    columns = ["date", "symbol", "score"]
    pd.testing.assert_frame_equal(first.predictions.loc[first.predictions.fold.eq(0), columns],
        second.predictions.loc[second.predictions.fold.eq(0), columns])


def test_predictions_require_ordered_input_keys():
    pytest.importorskip("torch")
    runner = _runner("gru")
    calendar, source = _source()
    runner._history_source = source
    runner._history_calendar = calendar
    class WrongKeys:
        _wfo_spec = runner.model_specs[0]
        def predict(self, inputs):
            return pd.Series(np.zeros(len(inputs.keys)), index=inputs.keys[::-1])
    with pytest.raises(WalkForwardRunError, match="ordered input keys"):
        runner._predict(WrongKeys(), source.iloc[:3], "test")
