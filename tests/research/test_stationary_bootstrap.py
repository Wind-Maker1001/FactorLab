"""Independent distributional and integration checks for stationary resampling."""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import numpy as np
import pytest

from factorlab.compute import ComputeConfig, ComputeUnavailableError
from factorlab.metrics.robustness import bootstrap_uncertainty
from factorlab.research.monte_carlo import MonteCarloConfig, MonteCarloInput, MonteCarloRunner
from factorlab.research.monte_carlo.resampling import stationary_indices


def historical(values):
    values = np.asarray(values)
    if values.ndim == 1:
        values = values[:, None]
    times = np.datetime64("2020-01-01") + np.arange(len(values))
    return MonteCarloInput(weights=np.full(values.shape[1], 1 / values.shape[1]),
        historical_returns=values, timestamps=times, available_at=times,
        as_of=times[-1] if len(times) else np.datetime64("2020-01-01"))


def config(**kwargs):
    return MonteCarloConfig(model="stationary_bootstrap", n_paths=kwargs.pop("n_paths", 37),
        n_steps=kwargs.pop("n_steps", 47), compute=ComputeConfig(device="cpu"), **kwargs)


def shard(args):
    c, inputs, first = args
    r = MonteCarloRunner(c).run(inputs, first_path=first)
    return r.terminal_values, r.maximum_drawdowns


def test_batches_and_process_shards_are_bitwise_identical():
    inputs = historical(np.random.default_rng(80).normal(0, .02, (23, 7)))
    c = config(seed=19, batch_size=1)
    reference = MonteCarloRunner(c).run(inputs)
    for batch in (3, 16, 100, None):
        other = MonteCarloRunner(replace(c, batch_size=batch)).run(inputs)
        np.testing.assert_array_equal(reference.terminal_values, other.terminal_values)
        np.testing.assert_array_equal(reference.maximum_drawdowns, other.maximum_drawdowns)
    with ProcessPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(shard, [(replace(c, n_paths=11), inputs, 0),
                                       (replace(c, n_paths=26, batch_size=7), inputs, 11)]))
    np.testing.assert_array_equal(reference.terminal_values, np.concatenate([r[0] for r in results]))
    np.testing.assert_array_equal(reference.maximum_drawdowns, np.concatenate([r[1] for r in results]))


def test_numeric_mean_configuration_serializes_result():
    import json
    result = MonteCarloRunner(config(mean_block_length=np.int64(7))).run(historical([.01, -.01]))
    restored = json.loads(json.dumps(result.to_dict()))
    assert restored["metadata"]["config"]["mean_block_length"] == 7.0


def test_scalar_definition_and_global_rng_isolation():
    steps, paths, length, seed = 23, 4, 3.5, 98
    np.random.seed(56)
    before = np.random.get_state()
    indices = stationary_indices(11, steps, paths, mean_block_length=length, seed=seed)
    after = np.random.get_state()
    np.testing.assert_array_equal(before[1], after[1])
    assert before[2:] == after[2:]
    for path in range(paths):
        rng = np.random.Generator(np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(path,))))
        restart = rng.random(steps) < 1 / length
        starts = rng.integers(11, size=steps)
        expected = [starts[0]]
        for t in range(1, steps):
            expected.append(starts[t] if restart[t] else (expected[-1] + 1) % 11)
        np.testing.assert_array_equal(indices[:, path], expected)


def test_geometric_lengths_marginals_and_circular_transition_law():
    # A restart may select the next index by chance. Correct the observable
    # break rate: q = p*(1-1/N), not p. Interior run lengths are Geometric(q).
    n, length = 101, 8
    indices = stationary_indices(n, 2000, 400, mean_block_length=length, seed=153)
    breaks = indices[1:] != (indices[:-1] + 1) % n
    q = (1 / length) * (1 - 1 / n)
    assert abs(breaks.mean() - q) < .002
    runs = []
    for column in breaks.T:
        locations = np.flatnonzero(column) + 1
        runs.extend(np.diff(locations))  # exclude both censored endpoints
    runs = np.asarray(runs)
    assert abs(runs.mean() - 1 / q) < .15
    for k in (1, 4, 10, 20):
        assert abs(np.mean(runs >= k) - (1 - q) ** (k - 1)) < .006
    counts = np.bincount(indices.ravel(), minlength=n) / indices.size
    assert np.max(abs(counts - 1 / n)) < .001
    assert np.any((indices[:-1] == n - 1) & (indices[1:] == 0))


def test_iid_limit_and_large_mean_block_length():
    iid = stationary_indices(13, 700, 200, mean_block_length=1, seed=9)
    assert abs(np.mean(iid[1:] == iid[:-1]) - 1 / 13) < .004
    circular = stationary_indices(3, 17, 5, mean_block_length=1e300, seed=9)
    np.testing.assert_array_equal(circular, (circular[0] + np.arange(17)[:, None]) % 3)


def test_ar1_dependence_matches_stationary_conditional_expectation():
    rng = np.random.default_rng(910)
    x = np.zeros(8000)
    for t in range(1, len(x)):
        x[t] = .8 * x[t - 1] + rng.normal()
    x -= x.mean()
    variance = np.mean(x * x)
    for length in (1, 4, 20):
        indices = stationary_indices(len(x), 500, 400, mean_block_length=length, seed=52)
        samples = x[indices]
        for lag in (1, 3, 8):
            expected = ((1 - 1 / length) ** lag
                        * np.mean(x * np.roll(x, -lag)) / variance)
            actual = np.mean(samples[:-lag] * samples[lag:]) / variance
            assert abs(actual - expected) < .035


def test_multi_asset_shared_indices_and_financial_reductions():
    history = np.column_stack([np.arange(1, 14) * .001, np.arange(1, 14) * -.002])
    c = config(n_paths=17, n_steps=51, seed=12, mean_block_length=4.5,
               save_full_paths=True, initial_value=321)
    result = MonteCarloRunner(c).run(historical(history))
    indices = stationary_indices(len(history), c.n_steps, c.n_paths,
        mean_block_length=c.mean_block_length, seed=c.seed)
    sampled = history[indices].transpose(1, 0, 2)
    np.testing.assert_allclose(result.asset_paths[:, 1:], np.cumprod(1 + sampled, axis=1))
    nav = 321 * np.cumprod(1 + sampled.mean(axis=2), axis=1)
    np.testing.assert_allclose(result.portfolio_paths[:, 1:], nav)
    full = np.column_stack([np.full(c.n_paths, 321), nav])
    drawdown = np.max(1 - full / np.maximum.accumulate(full, axis=1), axis=1)
    np.testing.assert_allclose(result.maximum_drawdowns, drawdown)
    np.testing.assert_allclose(result.terminal_returns, nav[:, -1] / 321 - 1)
    losses = -result.terminal_returns
    assert result.var == pytest.approx(np.quantile(losses, .95))
    # 17*.05 < 1: fractional-boundary CVaR equals the single largest loss.
    assert result.cvar == pytest.approx(losses.max())
    assert result.metadata["first_path"] == 0
    assert "PCG64" in result.metadata["rng"]


@pytest.mark.parametrize("values", [[0], [.02], [-1], [-.99, 3, 0, -.2]])
def test_short_constant_and_extreme_histories(values):
    result = MonteCarloRunner(config(n_steps=13)).run(historical(values))
    assert np.isfinite(result.terminal_values).all()
    assert np.all((result.maximum_drawdowns >= 0) & (result.maximum_drawdowns <= 1))
    if len(values) == 1:
        np.testing.assert_allclose(result.terminal_values, (1 + values[0]) ** 13)


@pytest.mark.parametrize("value", [0, -.5, float("nan"), float("inf"), True, "20", 1j])
def test_invalid_mean_lengths(value):
    with pytest.raises(ValueError, match="mean_block_length"):
        config(mean_block_length=value)


@pytest.mark.parametrize("values", [[np.nan], [np.inf], [-1.01]])
def test_invalid_returns(values):
    with pytest.raises(ValueError, match="historical_returns"):
        MonteCarloRunner(config()).run(historical(values))


def test_point_in_time_short_empty_and_backend_contracts(tmp_path):
    inputs = historical([.01, -.02])
    runner = MonteCarloRunner(config())
    with pytest.raises(ValueError, match="nonempty"):
        runner.run(historical(np.empty((0, 1))))
    with pytest.raises(ValueError, match="as_of"):
        runner.run(replace(inputs, as_of=np.datetime64("2019-01-01")))
    with pytest.raises(ValueError, match="as_of"):
        runner.run(replace(inputs, available_at=np.asarray(inputs.timestamps) + 5))
    with pytest.raises(ValueError, match="availability"):
        runner.run(replace(inputs, available_at=np.asarray(inputs.timestamps) - 1))
    gpu = replace(config(), compute=ComputeConfig(device="gpu"))
    with pytest.raises(ComputeUnavailableError):
        MonteCarloRunner(gpu).run(inputs)
    fallback = MonteCarloRunner(replace(gpu, compute=ComputeConfig(device="gpu", allow_fallback=True))).run(inputs)
    assert fallback.metadata["compute"]["fallback"]
    memory = runner.run(inputs)
    disk = runner.run(inputs, output_directory=tmp_path / "samples")
    np.testing.assert_array_equal(disk.terminal_values, memory.terminal_values)
    assert disk.cvar == pytest.approx(memory.cvar)


def test_generic_percentile_ci_and_nan_slot_policy():
    values = np.arange(17, dtype=float)
    values[4:7] = np.nan
    seed, identity, reps = 42, "mean", 201
    result = bootstrap_uncertainty(values, np.nanmean, repetitions=reps,
        mean_block_length=2.5, random_seed=seed, identity=identity, batch_size=7)
    from factorlab.metrics.robustness import _child_seed
    indices = stationary_indices(len(values), len(values), reps, mean_block_length=2.5,
        seed=_child_seed(seed, identity))
    estimates = np.nanmean(values[indices], axis=0)
    np.testing.assert_allclose([result["bootstrap_ci_lower"], result["bootstrap_ci_upper"]],
                               np.quantile(estimates, [.025, .975]))
    other = bootstrap_uncertainty(values, np.nanmean, repetitions=reps,
        mean_block_length=2.5, random_seed=seed, identity=identity, batch_size=201)
    assert result == other
    undefined = bootstrap_uncertainty(np.full(4, np.nan), lambda _: np.nan, repetitions=100)
    assert undefined["bootstrap_status"] == "INSUFFICIENT_VALID_REPLICATES"
    constant = bootstrap_uncertainty(np.ones(4), np.mean, repetitions=100)
    assert constant["bootstrap_ci_lower"] == constant["bootstrap_ci_upper"] == 1


@pytest.mark.parametrize("kwargs", [
    {"mean_block_length": "bad"}, {"mean_block_length": .5},
    {"first_path": -1}, {"n_steps": 0}, {"n_paths": True}, {"seed": -1},
])
def test_index_sampler_rejects_invalid_arguments(kwargs):
    parameters = dict(n_observations=7, n_steps=9, n_paths=5, mean_block_length=2, seed=0)
    parameters.update(kwargs)
    with pytest.raises(ValueError):
        stationary_indices(**parameters)


def test_existing_risk_statistics_accept_generic_intervals():
    from factorlab.research.monte_carlo import _loss_tail
    values = np.array([.02, -.03, .01, .04, -.01] * 8)
    def drawdown(sample):
        nav = np.r_[1.0, np.cumprod(1 + sample)]
        return np.max(1 - nav / np.maximum.accumulate(nav))
    for statistic in (np.mean, drawdown, lambda x: _loss_tail(-x, .95)[0],
                       lambda x: _loss_tail(-x, .95)[1]):
        result = bootstrap_uncertainty(values, statistic, repetitions=100, mean_block_length=3)
        assert result["bootstrap_status"] == "OK"
        assert result["estimate"] == pytest.approx(statistic(values))
        assert result["bootstrap_ci_lower"] <= result["bootstrap_ci_upper"]


def test_ci_joint_columns_and_other_methods():
    values = np.column_stack([np.arange(12), -np.arange(12)])
    for method in ("stationary_bootstrap", "moving_block_bootstrap", "iid_bootstrap"):
        result = bootstrap_uncertainty(values, lambda x: np.mean(x.sum(axis=1)),
            method=method, block_size=3, repetitions=100)
        assert result["bootstrap_status"] == "OK"
        assert result["bootstrap_ci_lower"] == result["bootstrap_ci_upper"] == 0
