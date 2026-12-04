"""Fresh-process risk/solver measurements at bounded research portfolio sizes."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tracemalloc

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"src"))


def measure(assets, observations, method):
    import numpy as np
    import pandas as pd
    import psutil
    import scipy
    import sklearn
    from threadpoolctl import threadpool_limits
    from factorlab.portfolio import (DenseRisk, OptimizationError, OptimizationInput,
        OptimizerConfig, PortfolioOptimizer, ReturnCalibration, estimate_risk)

    with threadpool_limits(limits=1):
        rng = np.random.default_rng(2004+assets+observations)
        names = [f"S{i:04d}" for i in range(assets)]
        values = rng.normal(0, .008, (observations, 5)) @ rng.normal(0, .4, (5, assets))
        values += rng.normal(0, .005, values.shape)
        returns = pd.DataFrame(values, columns=names, index=pd.date_range("2024-01-01", periods=observations))
        process = psutil.Process()
        rss_before = process.memory_info().rss
        tracemalloc.start()
        before = time.perf_counter()
        model = estimate_risk(returns, method="pca" if method == "pca_dense" else method,
                              factors=5, shrinkage=.2)
        if method == "pca_dense":
            model = DenseRisk(model.to_dense(), model.metadata)
        estimation_seconds = time.perf_counter()-before
        estimation_peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.reset_peak()
        benchmark = pd.Series(1/assets, index=names)
        mu = pd.Series(np.linspace(-.0001, .0001, assets), index=names)
        data = OptimizationInput(symbols=tuple(names), decision_time="2026-01-01", risk_model=model,
            benchmark_weights=benchmark, benchmark_as_of="2025-12-31", benchmark_definition="synthetic performance fixture",
            previous_weights=benchmark, expected_returns=mu, expected_return_definition="synthetic decimal daily means",
            expected_return_calibration=ReturnCalibration("declared synthetic expected returns", "2025-12-31", "daily"))
        optimizer = PortfolioOptimizer(OptimizerConfig(objective="active_mean_variance", risk_aversion=5,
            max_weight=3/assets, turnover_limit=.2, max_iterations=500))
        before = time.perf_counter()
        try:
            result = optimizer.optimize(data)
            solver = {"status": "success", "iterations": result.solver_status["iterations"],
                "variance": result.estimated_variance, "active_variance": result.active_variance,
                "weights": result.target_weights.tolist(), "checks": result.constraint_checks}
        except OptimizationError as exc:
            solver = {"status": exc.status, "message": str(exc), "diagnostics": exc.diagnostics}
        solve_seconds = time.perf_counter()-before
        optimization_peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        memory = process.memory_info()
        dense = model.to_dense().to_numpy()
        vector = np.arange(assets, dtype=float)/assets**2
        reference = dense @ vector
        difference = model.matvec(vector)-reference
        return {"assets": assets, "observations": observations, "method": method,
            "estimate_seconds": estimation_seconds, "solve_seconds": solve_seconds,
            "risk_storage_bytes": model.storage_bytes, "dense_storage_bytes": dense.nbytes,
            "operator_dense_max_abs_error": float(np.max(np.abs(difference))),
            "operator_dense_relative_error": float(np.linalg.norm(difference)/max(np.linalg.norm(reference), np.finfo(float).tiny)),
            "variance_dense_abs_error": abs(model.variance(vector)-float(vector @ dense @ vector)),
            "rss_before_bytes": rss_before, "rss_after_solve_bytes": memory.rss,
            "process_peak_working_set_bytes": memory.peak_wset,
            "estimate_traced_peak_bytes": estimation_peak, "optimization_traced_peak_bytes": optimization_peak,
            "solver": solver, "versions": {"python": sys.version, "numpy": np.__version__,
                "pandas": pd.__version__, "scipy": scipy.__version__, "sklearn": sklearn.__version__}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--assets", type=int)
    parser.add_argument("--observations", type=int)
    parser.add_argument("--method")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(measure(args.assets, args.observations, args.method), allow_nan=False))
        return
    results = []
    for assets, observations in ((20, 60), (100, 120), (300, 252), (500, 252)):
        for method in ("sample", "fixed", "ledoit_wolf", "oas", "pca", "pca_dense"):
            run = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--worker",
                "--assets", str(assets), "--observations", str(observations), "--method", method],
                capture_output=True, text=True, check=True, env={**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"})
            result = json.loads(run.stdout)
            results.append(result)
            print(f"{assets}x{observations} {method}: estimate={result['estimate_seconds']:.4f}s solve={result['solve_seconds']:.4f}s {result['solver']['status']}", flush=True)
    comparisons = []
    import numpy as np
    for assets in (20, 100, 300, 500):
        pair = [r for r in results if r["assets"] == assets and r["method"] in {"pca", "pca_dense"}]
        if all(r["solver"]["status"] == "success" for r in pair):
            comparisons.append({"assets": assets, "weight_max_abs_error": float(np.max(np.abs(
                np.asarray(pair[0]["solver"]["weights"])-pair[1]["solver"]["weights"]))),
                "active_variance_abs_error": abs(pair[0]["solver"]["active_variance"]-pair[1]["solver"]["active_variance"])})
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump({"protocol": "single fresh process per cell; single numerical thread; synthetic returns, not a financial backtest",
            "peak_definition": "Windows process lifetime peak working set before dense diagnostics; tracemalloc includes retained model/input allocations",
            "results": results, "pca_dense_comparisons": comparisons}, stream, indent=2, allow_nan=False)


if __name__ == "__main__":
    main()
