"""Independent geometric-block, AR(1) and frozen legacy-engine validation."""
import argparse
import importlib.util
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

import numpy as np

from factorlab.compute import ComputeConfig
from factorlab.research.monte_carlo import MonteCarloConfig, MonteCarloInput, MonteCarloRunner
from factorlab.research.monte_carlo.resampling import stationary_indices


def geometric_reference(history, steps, paths, length, seed):
    """Scalar concatenation of explicit Geometric(1/L) circular blocks."""
    rng = np.random.default_rng(seed)
    samples = np.empty((steps, paths))
    for column in range(paths):
        position = 0
        while position < steps:
            start = rng.integers(len(history))
            count = min(int(rng.geometric(1 / length)), steps - position)
            samples[position:position + count, column] = history[(start + np.arange(count)) % len(history)]
            position += count
    return samples


def legacy_regression(baseline):
    source = subprocess.run(["git", "show", f"{baseline}:src/factorlab/research/monte_carlo/__init__.py"],
        capture_output=True, text=True, check=True).stdout
    with tempfile.TemporaryDirectory(prefix="factorlab-legacy-mc-") as directory:
        path = Path(directory) / "baseline.py"
        path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("factorlab_mc_baseline", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        rng = np.random.default_rng(512)
        historical = rng.normal(.0003, .02, (67, 3))
        dates = np.datetime64("2020-01-01") + np.arange(len(historical))
        arguments = dict(weights=[.2, .3, .4], historical_returns=historical,
            timestamps=dates, available_at=dates, as_of=dates[-1],
            drift=[.04, .08, .02], volatility=[.1, .25, .17],
            correlation=[[1, .3, -.1], [.3, 1, .2], [-.1, .2, 1]])
        rows = []
        for model in ("gbm", "moving_block_bootstrap"):
            for batch in (1, 7, None):
                for seed in (0, 71):
                    parameters = dict(model=model, n_paths=31, n_steps=53, seed=seed,
                        block_size=11, batch_size=batch, save_full_paths=True, initial_value=100,
                        compute=ComputeConfig(device="cpu"))
                    previous = module.MonteCarloRunner(module.MonteCarloConfig(**parameters)).run(module.MonteCarloInput(**arguments))
                    current = MonteCarloRunner(MonteCarloConfig(**parameters)).run(MonteCarloInput(**arguments))
                    for field in ("terminal_values", "maximum_drawdowns", "portfolio_paths", "asset_paths"):
                        np.testing.assert_array_equal(getattr(current, field), getattr(previous, field))
                    for field in ("var", "cvar", "terminal_quantiles", "drawdown_quantiles", "loss_probability", "drawdown_breach_probability"):
                        assert getattr(current, field) == getattr(previous, field), field
                    for field in ("sample_hash", "rng", "reproducibility"):
                        assert current.metadata[field] == previous.metadata[field], field
                    rows.append(dict(model=model, batch=batch, seed=seed, exact=True))
        return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", default="d4d13f6e")
    args = parser.parse_args()
    rng = np.random.default_rng(1403)
    blocks = rng.geometric(1 / 8, size=500000)
    indices = stationary_indices(101, 2000, 400, mean_block_length=8, seed=153)
    breaks = indices[1:] != (indices[:-1] + 1) % 101
    q = (1 / 8) * (1 - 1 / 101)
    lengths = np.concatenate([np.diff(np.flatnonzero(b) + 1) for b in breaks.T])
    geometry = dict(target_mean=8, explicit_geometric_mean=float(blocks.mean()),
        observed_contiguous_run_mean=float(lengths.mean()), expected_observable_run_mean=1 / q,
        observable_break_probability=float(breaks.mean()), expected_observable_break_probability=q,
        maximum_marginal_frequency_error=float(np.max(abs(np.bincount(indices.ravel(), minlength=101) / indices.size - 1 / 101))))
    phi, slots = .8, 512
    x = np.zeros(8256)
    for t in range(1, len(x)):
        x[t] = phi * x[t - 1] + rng.normal(scale=np.sqrt(1 - phi**2))
    x = x[256:]
    x -= x.mean()
    rows = []
    for length in (1, 5, 20, 60):
        samples = x[stationary_indices(len(x), slots, 2000, mean_block_length=length, seed=441)]
        reference = geometric_reference(x, slots, 2000, length, seed=871)
        gamma = np.array([np.mean(x * np.roll(x, -lag)) for lag in range(slots)])
        expected_variance = (slots * gamma[0] + 2 * np.sum(
            (slots - np.arange(1, slots)) * (1 - 1 / length) ** np.arange(1, slots) * gamma[1:])) / slots**2
        rows.append(dict(length=length, sample_mean_variance=float(samples.mean(axis=0).var(ddof=1)),
            independent_geometric_mean_variance=float(reference.mean(axis=0).var(ddof=1)),
            exact_conditional_mean_variance=float(expected_variance),
            autocovariance_ratios={str(lag): dict(measured=float(np.mean(samples[:-lag] * samples[lag:]) / gamma[0]),
                expected=float((1 - 1 / length) ** lag * gamma[lag] / gamma[0])) for lag in (1, 3, 8)}))
        assert abs(rows[-1]["sample_mean_variance"] / expected_variance - 1) < .12
        assert abs(rows[-1]["independent_geometric_mean_variance"] / expected_variance - 1) < .12
    coverage = {length: 0 for length in (1, 5, 20, 60)}
    histories, replicates = 100, 399
    for trial in range(histories):
        series = np.empty(slots + 256)
        series[0] = rng.normal()
        for t in range(1, len(series)):
            series[t] = phi * series[t - 1] + rng.normal(scale=np.sqrt(1 - phi**2))
        series = series[256:]
        for length in coverage:
            sampled = series[stationary_indices(slots, slots, replicates,
                mean_block_length=length, seed=trial + 820)]
            lower, upper = np.quantile(sampled.mean(axis=0), [.025, .975])
            coverage[length] += int(lower <= 0 <= upper)
    result = dict(python=platform.python_version(), numpy=np.__version__, geometry=geometry,
        ar1=dict(phi=phi, stationary_variance=1, slots=slots, variance_comparisons=rows,
            mean_ci_coverage_experiment=dict(independent_histories=histories, replicates=replicates,
                nominal_coverage=.95, coverage={str(k): v / histories for k, v in coverage.items()},
                standard_error_at_nominal=float(np.sqrt(.95 * .05 / histories)))),
        legacy_baseline=args.baseline, legacy_exact_comparisons=legacy_regression(args.baseline))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
