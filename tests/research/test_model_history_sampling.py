import numpy as np
import pandas as pd
import pytest

from factorlab.dataset.sampling import HistorySampler
from factorlab.errors import ConfigurationError
from factorlab.models.factory import FeatureRequirement, InvalidModelSpec


@pytest.mark.parametrize('role', ['train', 'validation', 'test'])
@pytest.mark.parametrize('partitioned', [False, True])
def test_walk_forward_sequence_directions_follow_actual_axis(monkeypatch, role, partitioned):
    from types import SimpleNamespace
    from copy import copy
    from factorlab.validation.walk_forward import WalkForwardRunner
    import factorlab.validation.walk_forward as module
    calendar = pd.bdate_range('2024-01-01', periods=4)
    source = pd.DataFrame({'date': calendar, 'symbol': 'A',
                           'x': [1., np.nan, 3., 999.], 'y': [4., 5., 6., -999.]})
    original = source.copy(deep=True)
    req = FeatureRequirement(('y', 'x'), 'mask', 'reject', False,
                             representation='sequence', sequence_length=3)
    monkeypatch.setattr(module, 'DEFAULT_CATALOG', SimpleNamespace(resolve=lambda *args:
        SimpleNamespace(requirements=lambda spec: req)))
    runner = object.__new__(WalkForwardRunner)
    runner.model_specs = (object(),)
    runner.date_col, runner.symbol_col = 'date', 'symbol'
    runner._history_calendar = calendar
    class Source:
        def read_dates(self, dates):
            return source.loc[source.date.isin(dates)]
    runner._history_source = Source() if partitioned else source
    runner._sequence_directions = {'x': -1, 'y': 1}
    model = SimpleNamespace(_wfo_spec=SimpleNamespace(model_id='sequence', implementation_version='v1'))
    keys = source.iloc[[2]][['date', 'symbol']]
    batch = runner._model_input(model, keys, role)
    expected = HistorySampler(runner._history_source, calendar=calendar, requirement=req).sample(
        [(calendar[2], 'A')], role=role)
    np.testing.assert_equal(batch.values, expected.values * [1, -1])
    np.testing.assert_equal(batch.mask, expected.mask)
    np.testing.assert_equal(batch.history_dates, expected.history_dates)
    assert batch.keys.equals(expected.keys) and batch.role == role
    other_fold = copy(runner)
    other_fold._sequence_directions = {'x': 1, 'y': -1}
    opposite = other_fold._model_input(model, keys, role)
    np.testing.assert_equal(opposite.values, -batch.values)
    np.testing.assert_equal(runner._model_input(model, keys, role).values, batch.values)
    pd.testing.assert_frame_equal(source, original)


def requirement(**kwargs):
    return FeatureRequirement(("x",), "mask", "reject", False, **kwargs)


def test_calendar_history_isolation_order_and_missingness():
    calendar = pd.bdate_range("2024-01-01", periods=5)
    frame = pd.DataFrame({"date": [calendar[0], calendar[2], calendar[2]],
                          "symbol": ["A", "A", "B"], "x": [1., 3., 90.]})
    sampler = HistorySampler(frame, calendar=calendar,
                             requirement=requirement(representation="sequence", sequence_length=3))
    batch = sampler.sample([(calendar[2], "B"), (calendar[2], "A")], role="test")
    np.testing.assert_equal(batch.values[:, :, 0], [[np.nan, np.nan, 90.], [1., np.nan, 3.]])
    np.testing.assert_equal(batch.mask[:, :, 0], [[False, False, True], [True, False, True]])
    assert list(batch.keys) == [(calendar[2], "B"), (calendar[2], "A")]


def test_precalendar_padding_and_future_availability():
    calendar = pd.bdate_range("2024-01-01", periods=3)
    frame = pd.DataFrame({"date": calendar, "symbol": "A", "x": [1., 2., 3.],
                          "available_at": (calendar + pd.Timedelta(days=1)).tz_localize("UTC")})
    sampler = HistorySampler(frame, calendar=calendar, requirement=requirement(
        representation="sequence", sequence_length=3, availability_column="available_at"))
    batch = sampler.sample([(calendar[1], "A")], role="train", decision_times=[calendar[1]])
    np.testing.assert_equal(batch.values[0, :, 0], [np.nan, 1., np.nan])
    assert np.isnat(batch.history_dates[0, 0])


def test_partition_source_reads_only_batch_history():
    calendar = pd.bdate_range("2024-01-01", periods=10)

    class Source:
        def read_dates(self, dates):
            assert list(dates) == list(calendar[6:9])
            return pd.DataFrame({"date": dates, "symbol": "A", "x": [6., 7., 8.]})

    sampler = HistorySampler(Source(), calendar=calendar, requirement=requirement(
        representation="sequence", sequence_length=3, dtype="float32"))
    batch = sampler.sample([(calendar[8], "A")], role="validation")
    assert batch.values.dtype == np.float32
    np.testing.assert_equal(batch.values[0, :, 0], [6., 7., 8.])


def test_future_perturbation_preserves_historical_batch():
    calendar = pd.bdate_range("2024-01-01", periods=8)
    frame = pd.DataFrame({"date": calendar, "symbol": "A", "x": np.arange(8.)})
    req = requirement(representation="sequence", sequence_length=3)
    keys = [(calendar[3], "A")]
    expected = HistorySampler(frame, calendar=calendar, requirement=req).sample(keys, role="test")
    revised = frame.copy()
    revised.loc[revised.date > calendar[3], "x"] = -1e9
    actual = HistorySampler(revised, calendar=calendar, requirement=req).sample(keys, role="test")
    np.testing.assert_equal(actual.values, expected.values)
    np.testing.assert_equal(actual.mask, expected.mask)


def test_explicit_clock_requires_availability():
    calendar = pd.bdate_range("2024-01-01", periods=1)
    frame = pd.DataFrame({"date": calendar, "symbol": "A", "x": 1.})
    sampler = HistorySampler(frame, calendar=calendar, requirement=requirement())
    with pytest.raises(ConfigurationError, match="availability"):
        sampler.sample([(calendar[0], "A")], role="inference",
                       decision_times=["2024-01-01T01:00:00Z"])


@pytest.mark.parametrize("available_at, expected", [
    ("2024-01-01T00:00:00Z", 7.),
    ("2024-01-01T07:00:00Z", np.nan),
])
def test_premarket_clock_masks_close_only_observations(available_at, expected):
    calendar = pd.bdate_range("2024-01-01", periods=1)
    frame = pd.DataFrame({"date": calendar, "symbol": "A", "x": 7.,
                          "available_at": available_at})
    sampler = HistorySampler(frame, calendar=calendar,
                             requirement=requirement(availability_column="available_at"))
    batch = sampler.sample([(calendar[0], "A")], role="inference",
                           decision_times=["2024-01-01T01:00:00Z"])
    np.testing.assert_equal(batch.values[0, 0], expected)
    close = sampler.sample([(calendar[0], "A")], role="inference",
                           decision_times=["2024-01-01T07:00:00Z"])
    assert close.values[0, 0] == 7.


def test_tabular_and_sequence_are_distinct_contracts():
    assert requirement().axes == ("batch", "feature")
    with pytest.raises(InvalidModelSpec):
        requirement(sequence_length=60)
