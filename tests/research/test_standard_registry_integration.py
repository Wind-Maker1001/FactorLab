import numpy as np
import pandas as pd

from factorlab.factors.registry_v2 import FactorDefinition, FactorRegistryV2
from factorlab.factors.standard import catalog, compute
from factorlab.factors.preprocess import preprocess_cross_sections


def test_standard_registry_pins_and_calendar_gaps():
    calendar = pd.bdate_range("2024-01-01", periods=8)
    bars = pd.DataFrame({"date": calendar.delete(2), "symbol": "A",
                         "close": np.arange(7.) + 10})
    definitions = [FactorDefinition.standard("Alpha158", name) for name in ["MA5", "ROC5"]]
    registry = FactorRegistryV2()
    registry.register_many(definitions)
    actual = registry.compute(bars, [d.ref for d in definitions], calendar=calendar)
    expanded = bars.set_index("date").reindex(calendar).rename_axis("date").reset_index()
    expanded["symbol"] = "A"
    expected = compute(expanded, ["MA5", "ROC5"])
    np.testing.assert_allclose(actual["Alpha158_MA5"], expected.loc[expanded.date.isin(bars.date), "MA5"])
    assert definitions[0].lookback == 4
    assert definitions[1].lookback == 5
    assert len(catalog("Alpha360")) == 360


def test_qlib_ref_zero_broadcasts_first_loaded_observation():
    from factorlab.factors.standard import _call, _evaluate
    frame = pd.DataFrame({"close": [3., 7., 9.]})
    field = _call("field", "close")
    np.testing.assert_equal(_evaluate(_call("Ref", field, 0), frame, {}).to_numpy(), [3., 3., 3.])


def test_complete_alpha360_partitioned(tmp_path):
    from factorlab.dataset.partitioned import ChunkedConfig
    calendar = pd.bdate_range("2024-01-01", periods=65)
    bars = pd.DataFrame({"date": calendar, "symbol": "A"})
    for name in ("open", "high", "low", "close", "vwap", "volume"):
        bars[name] = np.arange(65.) + 10
    registry = FactorRegistryV2()
    refs = [registry.register(FactorDefinition.standard("Alpha360", item.name))
            for item in catalog("Alpha360")]
    snapshot = registry.freeze()
    expected = snapshot.compute(bars, refs, calendar=calendar)
    bundle = snapshot.compute_chunked(bars, refs, calendar=calendar,
        output_dir=tmp_path / "complete360", config=ChunkedConfig(workers=1, dates_per_batch=13))
    pd.testing.assert_frame_equal(bundle.to_frame(), expected, check_exact=True)


def test_raw_preprocessing_keeps_nonfinite_distribution():
    frame = pd.DataFrame({"date": [pd.Timestamp("2024-01-01")] * 3,
                          "x": [np.inf, np.nan, 2.]})
    actual = preprocess_cross_sections(frame, ["x"], method="none")
    np.testing.assert_equal(actual.x.to_numpy(), frame.x.to_numpy())
    np.testing.assert_equal(actual.raw_x.to_numpy(), frame.x.to_numpy())
