"""Numerical differential and resource measurements; QRF stays external.

Run with the research environment. GitHub access is required for --qrf.
"""
from __future__ import annotations

import argparse
import importlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import numpy as np
import psutil

from factorlab.metrics import overfitting as stats


REVISION = "9418295328632fbd73759b895cf137eed43f8303"


def qrf_comparison():
    with tempfile.TemporaryDirectory(prefix="p19-qrf-") as temporary:
        package = Path(temporary) / "backtester"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        for name in ("dsr", "haircut", "multitest", "pbo"):
            result = subprocess.run(["gh", "api", f"repos/DaruFinance/quant-research-framework/contents/backtester/{name}.py?ref={REVISION}",
                "-H", "Accept: application/vnd.github.raw+json"], check=True, capture_output=True)
            (package / (name + ".py")).write_bytes(result.stdout)
        sys.path.insert(0, temporary)
        dsr = importlib.import_module("backtester.dsr")
        haircut = importlib.import_module("backtester.haircut")
        pbo = importlib.import_module("backtester.pbo")
        rng = np.random.default_rng(1901)
        returns = rng.normal(.001, .01, 500)
        summary = stats.sharpe_summary(returns)
        trials = rng.normal(0, .03, 30)
        benchmark = stats.expected_maximum_sharpe(30, float(trials.var(ddof=1))).value
        ours = stats.deflated_sharpe_ratio(returns, trial_count=30, trial_sharpe_variance=float(trials.var(ddof=1))).value
        theirs = dsr.deflated_sharpe_ratio(summary.sharpe, trials, returns)
        # QRF standardizes moments by sample SD; use its moment convention in
        # the public summary API to separate equation parity from estimator choice.
        centered = (returns - returns.mean()) / returns.std(ddof=1)
        qrf_moments = {"sharpe": summary.sharpe, "n_obs": len(returns),
                       "skewness": float(np.mean(centered ** 3)), "kurtosis": float(np.mean(centered ** 4))}
        matched_summary = stats.SharpeSummary(len(returns), summary.sharpe, summary.annualized_sharpe,
            qrf_moments["skewness"], qrf_moments["kurtosis"])
        matched = stats.deflated_sharpe_ratio_from_summary(matched_summary,
            trial_count=30, trial_sharpe_variance=float(trials.var(ddof=1))).value
        comparisons = {"revision": REVISION, "dsr_matched_moments_absolute_error": abs(matched - theirs),
            "dsr_ours_population_moments": ours,
            "dsr_qrf_sample_sd_moments": theirs, "dsr_moment_convention_difference": ours - theirs,
            "expected_maximum_absolute_error": abs(benchmark - dsr.expected_max_sharpe_under_null(trials)),
            "qrf_moments": qrf_moments}
        errors = []
        for method in ("bonferroni", "bhy"):
            for sharpe in (-2., 0., 1.5, 4.):
                a = stats.normal_sharpe_haircut(sharpe, 500, 30, method, 252)
                b = haircut.haircut_sharpe_ratio(sharpe, 500, 30, method, 252)
                errors.append(abs(a.adjusted_sharpe - b["haircut_sr"]))
        comparisons["haircut_max_absolute_error"] = max(errors)
        matrix = rng.normal(0, .01, (160, 8))
        matrix[0] = 0  # QRF diff(prepend=first equity) inserts zero at t=0.
        ours_pbo = stats.cscv_pbo(matrix, partitions=8)
        theirs_pbo = pbo.cscv(np.cumsum(matrix, axis=0), S=8)
        comparisons["pbo_absolute_error"] = abs(ours_pbo.pbo - theirs_pbo["pbo"])
        comparisons["qrf_minbtl_expected_max_approximation"] = dsr.min_backtest_length(100, .1)
        comparisons["our_minbtl_expected_max_approximation"] = stats.minimum_backtest_length(.1, 100).value
        comparisons["gaussian_minbtl_upper_bound"] = 2 * math.log(100) / .1 ** 2
        assert comparisons["dsr_matched_moments_absolute_error"] < 1e-12
        assert abs(comparisons["our_minbtl_expected_max_approximation"] - comparisons["qrf_minbtl_expected_max_approximation"]) < 1e-10
        assert comparisons["expected_maximum_absolute_error"] < 1e-12
        assert comparisons["haircut_max_absolute_error"] < 1e-10
        assert comparisons["pbo_absolute_error"] < 1e-12
        sys.path.remove(temporary)
        return comparisons


def benchmark():
    process = psutil.Process()
    rows = []
    for t, n, s in ((542, 3, 8), (2000, 100, 16), (2000, 1000, 8)):
        matrix = np.random.default_rng(1901).normal(0, .01, (t, n))
        before = process.memory_info().rss
        start = time.perf_counter()
        result = stats.cscv_pbo(matrix, partitions=s, batch_size=128, retain_splits=False)
        elapsed = time.perf_counter() - start
        memory = process.memory_info()
        rows.append({"observations": t, "candidates": n, "partitions": s,
            "batch_size": 128, "retain_splits": False, "splits": result.total_splits,
            "wall_seconds": elapsed, "rss_before_bytes": before, "rss_after_bytes": memory.rss,
            "process_peak_wset_bytes": getattr(memory, "peak_wset", None), "pbo": result.pbo})
    rng = np.random.default_rng(1901)
    noise = rng.normal(0, .01, (2000, 40))
    signal = noise.copy()
    signal[:, 0] += .006
    return {"python": sys.version, "numpy": np.__version__, "cases": rows,
            "noise_pbo": stats.cscv_pbo(noise, partitions=8).pbo,
            "signal_pbo": stats.cscv_pbo(signal, partitions=8).pbo}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--qrf", action="store_true")
    args = parser.parse_args()
    results = {"benchmark": benchmark()}
    if args.qrf:
        results["qrf"] = qrf_comparison()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps(results, indent=2, allow_nan=False))
