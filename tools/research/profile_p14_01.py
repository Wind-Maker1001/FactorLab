"""Worker-side Tier-2 numerical profile using retained historical calibration."""
from __future__ import annotations

import argparse
import cProfile
import json
import inspect
from pathlib import Path
import sys
import pstats
from time import perf_counter, process_time

from benchmark_p13_01 import calibration, mc


def line_stages(task):
    """Diagnostic line timings; not throughput measurements."""
    stages = {}
    codes = {mc._worker_simulate_chunk.__code__, mc._simulate_paired_path_strategies.__code__}
    lines = {}
    for function in (mc._worker_simulate_chunk, mc._simulate_paired_path_strategies):
        source, first = inspect.getsourcelines(function)
        lines[function.__code__] = {first+i: text.strip() for i, text in enumerate(source)}
    simulation_lines = lines[mc._simulate_paired_path_strategies.__code__]
    boundaries = {label: next(n for n, text in simulation_lines.items() if text.startswith(marker))
                  for label, marker in (
                      ('orders', 'sells, buys ='), ('fills', 'for s, sz in sells:'),
                      ('valuation', 'c_t = close[t]'), ('risk', 'if nav_t > peak:'),
                      ('summary', 'out_metrics[version] ='))}
    state = {}

    def tracer(frame, event, arg):
        if frame.f_code not in codes:
            return None
        now = perf_counter()
        previous = state.pop(id(frame), None)
        if previous is not None:
            lineno, started = previous
            text = lines[frame.f_code].get(lineno, '')
            stage = None
            if frame.f_code == mc._worker_simulate_chunk.__code__:
                if 'generate_joint_path(' in text:
                    stage = 'market_generation'
            elif 'builder(close' in text:
                stage = 'rolling_indicators_and_residuals'
            elif '_fast_ridge_residual_forecast(' in text:
                stage = 'ridge_inputs_and_prediction'
            elif '_compute_targets(' in text and not text.startswith('def '):
                stage = 'account_dependent_targets'
            elif 'return simulate(' in text:
                stage = 'native_targets_execution_valuation_risk'
            elif boundaries['orders'] <= lineno < boundaries['fills']:
                stage = 'order_generation'
            elif boundaries['fills'] <= lineno < boundaries['valuation']:
                stage = 'fills_cash_constraints_and_fees'
            elif boundaries['valuation'] <= lineno < boundaries['risk']:
                stage = 'daily_valuation'
            elif boundaries['risk'] <= lineno < boundaries['summary']:
                stage = 'path_risk_and_exposure'
            else:
                stage = 'python_preparation_and_loop_overhead'
            if stage is not None:
                stages[stage] = stages.get(stage, 0.) + now-started
        if event in ('call', 'line'):
            state[id(frame)] = (frame.f_lineno, perf_counter())
        return tracer

    sys.settrace(tracer)
    try:
        mc._worker_simulate_chunk(task)
    finally:
        sys.settrace(None)
    return stages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--paths', type=int, default=32)
    parser.add_argument('--models', nargs='+', default=['sync_mbb'])
    parser.add_argument('--account-backend', choices=['python', 'native'])
    parser.add_argument('--indicator-backend', choices=['reference', 'array'], default='array')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    data = calibration(args.package)
    report = {}
    for model in args.models:
        task = dict(data, model=model, seed=1729, horizon=252,
                    fee_rate=.001, slippage_bps=0., volume_cap_ratio=.001,
                    path_ids=list(range(args.paths)))
        task['account_backend'] = args.account_backend
        task['indicator_backend'] = args.indicator_backend
        start, cpu = perf_counter(), process_time()
        result = mc._worker_simulate_chunk(task)
        report[model] = dict(paths=args.paths, seconds=perf_counter()-start,
                             cpu_seconds=process_time()-cpu)
        (args.output/f'{model}-financial.json').write_text(json.dumps(result), encoding='utf-8')
        profiler = cProfile.Profile()
        profiler.runcall(mc._worker_simulate_chunk, task)
        profiler.dump_stats(str(args.output/f'{model}.prof'))
        with (args.output/f'{model}-profile.txt').open('w', encoding='utf-8') as stream:
            stats = pstats.Stats(profiler, stream=stream).strip_dirs()
            stats.sort_stats('cumulative').print_stats(90)
            stats.sort_stats('tottime').print_stats(60)
        report[model]['diagnostic_line_seconds'] = line_stages(task)
        print(json.dumps({model: report[model]}), flush=True)
    (args.output/'measurements.json').write_text(json.dumps(report, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
