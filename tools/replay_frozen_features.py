"""Reuse market-only kernels while running an external frozen portfolio replay.

Run with ``python -I tools/replay_frozen_features.py --replay-script <runner.py>``
plus the repaired runner's checkout/source/market/delivery/panel-cache/window/
variant/sessions/output arguments. The supplied source must be trusted executable
research code, not an arbitrary strategy upload. This tool is single-process and
must not run concurrently with other strategies in the same interpreter.
"""
import os

for key in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[key] = '1'

import argparse
import importlib.util
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--replay-script', type=Path, required=True)
    for name in ('checkout', 'source', 'market', 'delivery', 'output', 'panel-cache'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--variant', choices=['expanded_equal', 'expanded_dynamic'], default='expanded_dynamic')
    parser.add_argument('--window', choices=['early', 'development', 'recent'], default='development')
    parser.add_argument('--sessions', type=int, default=70)
    args = parser.parse_args()
    sys.path[:0] = [str(args.checkout / 'src'), str(args.source)]

    import numpy as np
    import pandas as pd
    import signal_entry
    import return_rules
    import iterate_400
    from sector_iterations.common import TICKERS
    from factorlab.research.frozen_features import FrozenFeatureSession

    cache = args.panel_cache
    index = pd.DatetimeIndex(np.load(cache / 'dates.npy', mmap_mode='r'))
    benchmark = pd.Series(np.load(cache / 'benchmark.npy', mmap_mode='r'), index=index)
    close = pd.DataFrame(np.load(cache / 'close.npy', mmap_mode='r'), index=index, columns=TICKERS, copy=False)
    configuration = json.loads((args.delivery / '06_combined_expanded_dynamic/config.json').read_text(encoding='utf-8'))
    bounds = configuration['calendar']['windows'][args.window]
    dates = benchmark.loc[bounds['start']:bounds['end']].index
    if args.sessions:
        dates = dates[:args.sessions]
    cutoff = index[index < dates[-1]][-1]
    rolling, iteration = return_rules.rolling_features, iterate_400.features

    def rolling_kernel(market, benchmark, names):
        return_rules.FEATURES.clear()
        return rolling(market, benchmark, names)

    def iteration_kernel(market, benchmark, names):
        iterate_400.CACHE.clear()
        return iteration(market, benchmark, names)

    scope = FrozenFeatureSession(close.loc[:cutoff], benchmark.loc[:cutoff],
                                 {'return_rules': rolling_kernel, 'iterate_400': iteration_kernel})
    original_entry = signal_entry.SleeveSignal

    def entry(*positional, **keywords):
        return_rules.rolling_features = lambda market, benchmark, names: scope.get(
            'return_rules', names, benchmark.index[-1])
        iterate_400.features = lambda market, benchmark, names: scope.get(
            'iterate_400', names, benchmark.index[-1])
        try:
            return original_entry(*positional, **keywords)
        finally:
            return_rules.rolling_features = rolling
            iterate_400.features = iteration

    spec = importlib.util.spec_from_file_location('repaired_replay', args.replay_script)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    signal_entry.SleeveSignal = entry
    try:
        runner.run(args)
    finally:
        signal_entry.SleeveSignal = original_entry
    (args.output / 'feature-metrics.json').write_text(json.dumps(
        dict(stats=dict(scope.stats), retained_bytes=int(scope.retained_bytes)), indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
