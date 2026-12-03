"""Frozen-history resampling sensitivity study; no public task registration."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from time import perf_counter

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from factorlab.compute import ComputeConfig
from factorlab.experiments.research_selection import probe_resources
from factorlab.metrics.robustness import bootstrap_uncertainty
from factorlab.research.monte_carlo import MonteCarloConfig, MonteCarloInput, MonteCarloRunner
from factorlab.research.monte_carlo.reliability import quantile_interval


def sharpe(values):
    """Annualized daily Sharpe, sample standard deviation, zero risk-free rate."""
    sd = np.std(values, ddof=1)
    return float(np.sqrt(252) * np.mean(values) / sd) if sd > 0 else np.nan


def load_frozen(package):
    """Return aligned frozen net returns and a three-asset adjusted-close panel."""
    accounts = {}
    for name in ("v179", "v182"):
        frame = pd.read_parquet(package / f"accounts/{name}/target/normal/daily.parquet")
        # net_daily includes the first day's return from the USD 300,000 anchor.
        accounts[name] = frame["net_daily"].rename(name)
    market = pd.concat({name: pd.read_parquet(package / f"fixtures/target/{name}.parquet")["close"]
                        for name in ("QQQ", "AAPL", "JPM")}, axis=1)
    market = market.pct_change(fill_method=None)
    dates = accounts["v179"].index
    if not accounts["v182"].index.equals(dates):
        raise ValueError("frozen account calendars differ")
    market = market.reindex(dates)
    if not np.isfinite(market.to_numpy()).all() or any(not np.isfinite(x).all() for x in accounts.values()):
        raise ValueError("common frozen window must have complete observations; no calendar compression")
    datasets = {name: frame.to_numpy()[:, None] for name, frame in accounts.items()}
    datasets["market_equal_weight"] = market.to_numpy()
    return dates, datasets


def peak_rss():
    if os.name == "nt":
        import psutil
        return int(psutil.Process().memory_info().peak_wset)
    import resource
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(value if sys.platform == "darwin" else value * 1024)


def run_case(args):
    dates, datasets = load_frozen(args.package)
    values = datasets[args.dataset]
    slots, assets = values.shape
    times = dates.to_numpy(dtype="datetime64[ns]")
    cutoff = np.datetime64(args.as_of, "ns")
    inputs = MonteCarloInput(weights=np.full(assets, 1 / assets), historical_returns=values,
        timestamps=times, available_at=np.full(slots, cutoff), as_of=cutoff)
    iid = args.method == "iid_bootstrap"
    model = "stationary_bootstrap" if iid else args.method
    config = MonteCarloConfig(model=model, n_paths=args.paths, n_steps=slots, seed=args.seed,
        batch_size=args.batch_size, block_size=1 if iid else args.length,
        mean_block_length=1 if iid else args.length, save_full_paths=True,
        compute=ComputeConfig(device="cpu"))
    resources = probe_resources(include_gpu=False)
    # Retained NAV + asset histories, input data, and the runner's existing
    # conservative batch-workspace estimate; RSS also includes imports/runtime.
    estimated = (args.paths * (slots + 1) * (assets + 1) * 8
                 + args.batch_size * (8 * ((8 * assets + 16) * slots + 128) + 4096)
                 + 256 * 1024**2)
    if estimated > min(args.memory_mb * 1024**2, resources["host_available_bytes"]):
        raise ValueError("requested study exceeds the host-memory planning budget")
    started = perf_counter()
    with threadpool_limits(limits=args.threads):
        result = MonteCarloRunner(config).run(inputs)
        simulation_seconds = perf_counter() - started
        daily = result.portfolio_paths[:, 1:] / result.portfolio_paths[:, :-1] - 1
        sd = daily.std(axis=1, ddof=1)
        sharpes = np.divide(np.sqrt(252) * daily.mean(axis=1), sd,
                            out=np.full(args.paths, np.nan), where=sd > 0)
        lagged = {}
        centered = daily - daily.mean(axis=1, keepdims=True)
        variance = np.mean(centered * centered)
        history = values.mean(axis=1)
        hc = history - history.mean()
        for lag in (1, 5, 20):
            lagged[str(lag)] = dict(original=float(np.mean(hc[:-lag] * hc[lag:]) / np.mean(hc * hc)),
                sampled=float(np.mean(centered[:, :-lag] * centered[:, lag:]) / variance))
        ci_started = perf_counter()
        ci = bootstrap_uncertainty(history, sharpe, method=args.method, block_size=args.length,
            mean_block_length=args.length, repetitions=args.paths, batch_size=args.batch_size,
            random_seed=args.seed, identity="annualized_sharpe")
        ci_seconds = perf_counter() - ci_started
        joint = None
        if assets > 1:
            sampled_returns = result.asset_paths[:, 1:] / result.asset_paths[:, :-1] - 1
            sampled_corr = np.corrcoef(sampled_returns.reshape(-1, assets), rowvar=False)
            original_corr = np.corrcoef(values, rowvar=False)
            joint = dict(original=original_corr.tolist(), sampled=sampled_corr.tolist(),
                         max_absolute_difference=float(np.max(abs(sampled_corr - original_corr))))
        net_quantiles = {str(q): float(np.quantile(result.terminal_returns, q)) for q in (.05, .5, .95)}
        output = dict(dataset=args.dataset, method=args.method, length=args.length, seed=args.seed,
            paths=args.paths, steps=slots, batch_size=args.batch_size, first_date=str(dates[0].date()),
            last_date=str(dates[-1].date()), sample_hash=result.metadata["sample_hash"],
            sharpe_ci=ci, path_sharpe_quantiles=np.quantile(sharpes, [.025, .5, .975]).tolist(),
            net_return_quantiles=net_quantiles, net_return_mean=float(result.terminal_returns.mean()),
            var95=result.var, cvar95=result.cvar, maximum_drawdown_mean=float(result.maximum_drawdowns.mean()),
            maximum_drawdown_quantiles={str(q): float(np.quantile(result.maximum_drawdowns, q)) for q in (.05, .5, .95)},
            var95_simulation_interval=quantile_interval(-result.terminal_returns, .95),
            acovariance_lag_ratios=lagged, joint_correlation=joint,
            simulation_seconds=simulation_seconds, sharpe_ci_seconds=ci_seconds,
            total_seconds=perf_counter() - started, process_peak_rss_bytes=peak_rss(),
            planned_host_bytes=estimated, resources=resources, config=asdict(config),
            rng=result.metadata["rng"], numpy_version=np.__version__, pandas_version=pd.__version__,
            python_version=platform.python_version(), threads=args.threads)
    args.case_output.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--as-of", help="UTC snapshot observation/cutoff time, default current ingestion time")
    parser.add_argument("--paths", type=int, default=256)
    parser.add_argument("--seeds", type=int, nargs="+", default=[17, 43, 101])
    parser.add_argument("--lengths", type=int, nargs="+", default=[5, 20, 60])
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--memory-mb", type=int, default=1024)
    parser.add_argument("--case-output", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--dataset", help=argparse.SUPPRESS)
    parser.add_argument("--method", help=argparse.SUPPRESS)
    parser.add_argument("--length", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--seed", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.as_of is None:
        args.as_of = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    if min(args.paths, args.batch_size, args.threads, args.memory_mb, *args.lengths) < 1 or args.paths < 100:
        parser.error("positive budgets/lengths and at least 100 paths are required")
    if args.case_output:
        run_case(args)
        return
    if args.output is None:
        parser.error("--output is required")
    args.output.mkdir(parents=True, exist_ok=False)
    dates, datasets = load_frozen(args.package)
    rows = []
    for dataset in datasets:
        cases = [("iid_bootstrap", 1)] + [(method, length)
            for method in ("moving_block_bootstrap", "stationary_bootstrap") for length in args.lengths]
        for method, length in cases:
            for seed in args.seeds:
                with tempfile.TemporaryDirectory(prefix="factorlab-bootstrap-case-") as temporary:
                    destination = Path(temporary) / "case.json"
                    command = [sys.executable, "-I", "-m", "factorlab.experiments.stationary_bootstrap_study",
                        "--package", str(args.package), "--as-of", args.as_of, "--case-output", str(destination),
                        "--dataset", dataset, "--method", method, "--length", str(length), "--seed", str(seed),
                        "--paths", str(args.paths), "--batch-size", str(args.batch_size),
                        "--threads", str(args.threads), "--memory-mb", str(args.memory_mb)]
                    subprocess.run(command, check=True)
                    row = json.loads(destination.read_text(encoding="utf-8"))
                rows.append(row)
                print(f"{dataset} {method} L={length} seed={seed}: {row['simulation_seconds']:.3f}s", flush=True)
    repeated = []
    for dataset in datasets:
        for method, length in [("iid_bootstrap", 1)] + [(m, l) for m in ("moving_block_bootstrap", "stationary_bootstrap") for l in args.lengths]:
            subset = [r for r in rows if (r["dataset"], r["method"], r["length"]) == (dataset, method, length)]
            repeated.append(dict(dataset=dataset, method=method, length=length,
                metrics={metric: dict(mean=float(np.mean([r[metric] for r in subset])),
                    standard_deviation=float(np.std([r[metric] for r in subset], ddof=1)) if len(subset) > 1 else None)
                    for metric in ("var95", "cvar95", "net_return_mean", "maximum_drawdown_mean", "simulation_seconds")}))
    summary = dict(schema_version=1, kind="historical_resampling_sensitivity", financial_evidence=False,
        source_package=str(args.package), source_files=[f"accounts/{v}/target/normal/daily.parquet" for v in ("v179", "v182")]
            + [f"fixtures/target/{a}.parquet" for a in ("QQQ", "AAPL", "JPM")],
        first_date=str(dates[0].date()), last_date=str(dates[-1].date()),
        interpretation="HISTORICAL_REUSE_PSEUDO_OOS; frozen NAV resampling, not strategy execution on regenerated markets",
        as_of=args.as_of,
        time_semantics="observation=session date label; all available_at=as_of=study snapshot ingestion UTC, conservatively not backdated to historical close; retrospective frozen-history study",
        repetitions=repeated, cases=rows)
    (args.output / "measurements.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
