"""Exact account/indicator differential on identical generated market arrays."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark_p13_01 import calibration, mc, np

MODELS = ('corr_gbm', 'sync_mbb', 'regime_cond_bootstrap',
          'down_jump_stress', 'corr_shock_stress', 'student_t_garch')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--paths', type=int, default=32)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    data = calibration(args.package)
    original = mc._simulate_paired_path_strategies
    compared = 0

    def differential(close, opening, volume, sp, **kwargs):
        nonlocal compared
        kwargs.pop('account_backend', None)
        kwargs.pop('indicator_backend', None)
        reference, native = {}, {}
        expected = original(close, opening, volume, sp, **kwargs,
                            indicator_backend='reference', account_backend='python', trace=reference)
        actual = original(close, opening, volume, sp, **kwargs,
                          indicator_backend='array', account_backend='native', trace=native)
        np.testing.assert_equal(actual, expected)
        for version in reference:
            np.testing.assert_array_equal(native[version], reference[version], err_msg=version)
        compared += 1
        return actual

    mc._simulate_paired_path_strategies = differential
    report = []
    try:
        for model in MODELS:
            for seed in (1729, 2718):
                for fee, slip, capacity in ((.001, 0., .001), (.003, 10., .0002)):
                    start = perf_counter()
                    task = dict(data, model=model, seed=seed, horizon=252,
                                fee_rate=fee, slippage_bps=slip, volume_cap_ratio=capacity,
                                path_ids=range(args.paths))
                    mc._worker_simulate_chunk(task)
                    row = dict(model=model, seed=seed, paths=args.paths, fee=fee,
                               slippage_bps=slip, capacity=capacity,
                               exact_daily_trace=True, seconds=perf_counter()-start)
                    report.append(row)
                    print(json.dumps(row), flush=True)
                    (args.output/'differential.json').write_text(
                        json.dumps(dict(compared_paths=compared, runs=report), indent=2), encoding='utf-8')
    finally:
        mc._simulate_paired_path_strategies = original


if __name__ == '__main__':
    main()
