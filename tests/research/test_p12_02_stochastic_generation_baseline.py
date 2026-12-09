"""Frozen legacy paths, including neighbours of both seeded batch boundaries."""
import ast
import inspect
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from factorlab.experiments import grid_synthetic, grid_r10_study, p8_r11_study
from factorlab.research.monte_carlo import MonteCarloInput
from factorlab.research.regime_jump import CalibrationError

GOLDEN = Path(__file__).parents[1] / "fixtures" / "p12_02_stochastic"
KEYS = ("gbm_low_vol_0.5x", "gbm_base_vol_1.0x", "gbm_high_vol_2.0x",
        "moving_block_bootstrap_24h", "regime_bootstrap_24h", "jump_stress_downside")


@pytest.fixture
def calibration(monkeypatch):
    rng = np.random.default_rng(721)
    returns = rng.normal(0, 0.007, 4095)
    closes = 132.89 * np.exp(np.r_[0, np.cumsum(returns)])
    times = pd.date_range("2024-01-01", periods=len(closes), freq="h", tz="UTC")
    bars = [{"time": t.isoformat(), "close": p} for t, p in zip(times, closes)]
    identity = {"acquired_at": times[-1].isoformat(), "source": "baseline-fixture", "data_version": "1"}
    def historical(snapshot, *, as_of, initial_price):
        return MonteCarloInput(
            weights=[1.0], drift=[0.0001], volatility=[0.007],
            historical_returns=(closes[1:] / closes[:-1] - 1)[:, None],
            timestamps=(times[1:] + pd.Timedelta(hours=1)).tolist(),
            available_at=(times[1:] + pd.Timedelta(hours=1)).tolist(),
            as_of=as_of, assets=("BINANCE:USDM:NVDAUSDT",), initial_prices=[initial_price],
        ), {"volatility": 0.007}
    monkeypatch.setattr(grid_synthetic, "load_hourly", lambda _: (bars, identity))
    monkeypatch.setattr(grid_synthetic, "historical_input", historical)
    # R10's old generator contains a local import.
    from factorlab.experiments import grid_empirical
    monkeypatch.setattr(grid_empirical, "load_hourly", grid_synthetic.load_hourly)


def r10_generator_prefix(**kwargs):
    # Stop before lifecycle evaluation; exercise the production output adapter.
    source = ast.parse(inspect.getsource(grid_r10_study.run_stochastic_mc_tail_risk))
    node = source.body[0]
    stop = next(i for i, n in enumerate(node.body) if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "funding_overlays" for t in n.targets))
    node.body = node.body[:stop] + [ast.Return(value=ast.Name(id="scenario_paths", ctx=ast.Load()))]
    namespace = dict(vars(grid_r10_study))
    exec(compile(ast.fix_missing_locations(source), "r10-adapter", "exec"), namespace)
    return namespace[node.name](Path("fixture"), None, None, **kwargs)


@pytest.mark.parametrize("study", ["r09", "r10", "r11"])
@pytest.mark.parametrize("calibration_error", [False, True])
def test_fixed_seed_frozen_paths(calibration, monkeypatch, study, calibration_error):
    if calibration_error:
        def unavailable(**kwargs):
            raise CalibrationError("insufficient calibration")
        monkeypatch.setattr(grid_synthetic, "RegimeBootstrap", unavailable)
    metadata = json.loads((GOLDEN / "metadata.json").read_text(encoding="utf-8"))
    expected = metadata["studies"][study]
    kwargs = {key: metadata[key] for key in ("anchor_price", "n_steps", "seed")}
    count = metadata["n_paths"]
    if study == "r09":
        output, receipt, start = grid_synthetic.generate_stochastic_grid_paths(
            Path("fixture"), n_paths_map=dict.fromkeys(KEYS, count), **kwargs)
        actual = {k: (description, paths) for k, (description, _, paths) in output.items()}
    elif study == "r11":
        actual, receipt, start = p8_r11_study._generate_mc_paths(
            Path("fixture"), n_paths_map=dict.fromkeys(KEYS, count), **kwargs)
    else:
        actual = {k: (volatility, paths) for k, volatility, paths in r10_generator_prefix(n_paths=count, **kwargs)}
    if study != "r10":
        assert (receipt, start) == (expected["receipt"], expected["start_iso"])
    keys = [key for key in expected["scenarios"] if not (calibration_error and key == "regime_bootstrap_24h")]
    assert list(actual) == keys
    with np.load(GOLDEN / "paths.npz") as golden:
        for key in keys:
            assert list(actual[key][:-1]) == expected["scenarios"][key]
            assert actual[key][-1].shape == (count, metadata["n_steps"] + 1)
            np.testing.assert_array_equal(actual[key][-1][metadata["path_indices"]], golden[study + "__" + key])


def test_r11_zero_and_omitted_counts(calibration):
    counts = {"gbm_low_vol_0.5x": 0, "gbm_high_vol_2.0x": -1, "jump_stress_downside": 67}
    actual, _, _ = p8_r11_study._generate_mc_paths(
        Path("fixture"), anchor_price=132.89, n_paths_map=counts, n_steps=49, seed=912)
    assert list(actual) == ["jump_stress_downside"]
    metadata = json.loads((GOLDEN / "metadata.json").read_text(encoding="utf-8"))
    with np.load(GOLDEN / "paths.npz") as golden:
        np.testing.assert_array_equal(actual["jump_stress_downside"][-1][metadata["path_indices"]],
                                      golden["r11__jump_stress_downside"])
