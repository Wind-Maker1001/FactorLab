"""Attribute real sleeve and budget object lifetimes outside isolated-worker acceptance."""
import argparse
import gc
import json
import os
from pathlib import Path
import sys
import time

for name in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from factorlab.trading.storage import decode
from factorlab.strategies.portfolio_signal_runtime import PortfolioSignalStrategy
import factorlab.strategies.risk_budget as budgets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--build-plan', type=Path, required=True)
    parser.add_argument('--scenario', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.source.resolve()))
    from signal_entry import SleeveSignal
    from return_rules import FEATURES
    from iterate_400 import CACHE
    import numpy as np
    import pandas as pd

    process = psutil.Process()
    records = []

    def storage_bytes(value, seen):
        if isinstance(value, dict):
            return sum(storage_bytes(v, seen) for v in value.values())
        if isinstance(value, (list, tuple)):
            return sum(storage_bytes(v, seen) for v in value)
        if isinstance(value, (pd.DataFrame, pd.Series)):
            return storage_bytes(value.to_numpy(copy=False), seen)
        if isinstance(value, np.ndarray):
            while isinstance(value.base, np.ndarray):
                value = value.base
            key = id(value)
            if key not in seen:
                seen.add(key)
                return value.nbytes
        return 0

    def mark(stage, owned=None):
        seen = set()
        records.append(dict(stage=stage, memory=process.memory_full_info()._asdict(),
                            threads=process.num_threads(),
                            retained_cache_array_bytes=storage_bytes([FEATURES, CACHE], seen),
                            additional_sleeve_array_bytes=storage_bytes(owned, seen),
                            cpu_seconds=time.process_time()))
        args.output.write_text(json.dumps(records, indent=2), encoding='utf-8')

    class ObservedSleeve(SleeveSignal):
        def __init__(self, version, *a, **kw):
            self.observed_version = version
            mark(version + ':before_features')
            super().__init__(version, *a, **kw)
            mark(version + ':after_features', [self.features, self.strategy.features])

        def calculate(self, *a, **kw):
            result = super().calculate(*a, **kw)
            mark(self.observed_version + ':after_signal', self.features)
            return result

    original_budget = budgets.risk_budget

    def observed_budget(history):
        mark('budget:before_scipy_import')
        from scipy.optimize import minimize  # noqa: F401
        mark('budget:after_scipy_import')
        result = original_budget(history)
        mark('budget:after_solve')
        return result

    budgets.risk_budget = observed_budget
    scenario = json.loads(args.scenario.read_text(encoding='utf-8'))
    root = args.scenario.parent
    recipe = next(r for r in json.loads(args.build_plan.read_text())
                  if r['configuration']['version'] == 'expanded_dynamic')
    runtime = PortfolioSignalStrategy(recipe['account_id'], recipe['capital'], recipe['configuration'],
                                      recipe['signal_module'], recipe['signal_function'])
    runtime._signal = lambda: ObservedSleeve
    state = decode(json.loads((root / scenario['initial_state']).read_text()))
    event = decode(json.loads((root / scenario['events'][0]).read_text()))
    mark('before_decision')
    decision = runtime.decide(event, state)
    mark('after_decision')
    gc.collect()
    mark('after_gc')
    print(json.dumps(dict(records=str(args.output), information_date=
                         decision.state['checkpoint']['portfolio']['budget']['information_date'])), flush=True)


if __name__ == '__main__':
    main()
