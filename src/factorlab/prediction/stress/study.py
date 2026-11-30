"""Bounded offline PM scenarios using existing compute and MC statistics."""
import argparse
from contextlib import nullcontext
from dataclasses import asdict
import json
from pathlib import Path
import platform
from time import perf_counter, process_time

import numpy as np

from factorlab.compute.parallel import create_process_pool, chunksize_for_tasks
from factorlab.prediction.stress.model import Basket, scenarios, simulate
from factorlab.research.monte_carlo.reliability import summarize_paths, wilson_interval


def distribution(values):
    values = np.asarray(values, dtype=float)
    return dict(mean=float(values.mean()), minimum=float(values.min()), maximum=float(values.max()),
                quantiles={str(q): float(np.quantile(values, q)) for q in (.01, .05, .5, .95, .99)})


def summarize(rows, *, resamples, seed):
    returns = np.array([x['terminal_return'] for x in rows])
    attempts = sum(x['attempts'] for x in rows)
    waits = [x['settlement_wait_days'] for x in rows if x['filled_legs']]
    result = summarize_paths(-returns, [x['maximum_drawdown'] for x in rows],
                             resamples=resamples, bootstrap_seed=seed)
    result.update(returns=distribution(returns),
                  distributions={k: distribution([x[k] for x in rows]) for k in (
                      'maximum_drawdown', 'utilization', 'peak_utilization', 'opportunities',
                      'attempts', 'maximum_settlement_wait_days', 'duration_days')},
                  incomplete_per_attempt=sum(x['incomplete'] for x in rows) / attempts if attempts else None,
                  path_incomplete_probability=wilson_interval(sum(x['incomplete'] > 0 for x in rows), len(rows)),
                  no_fill_probability=wilson_interval(sum(x['filled_legs'] == 0 for x in rows), len(rows)),
                  settlement_wait_filled_path_mean_days=distribution(waits) if waits else None,
                  worst_path=min(rows, key=lambda x: x['terminal_return']))
    return result


def precision(cells):
    """Prespecified conditional MC tolerances, not acceptance of market validity."""
    final = cells[-1]['statistics']
    reasons = []
    for confidence, tail in final['tails'].items():
        interval = tail['var_interval']
        width = (interval['upper'] - interval['lower']
                 if interval['upper'] is not None and interval['lower'] is not None else None)
        cvar = tail['cvar_interval']
        if tail['expected_tail_paths'] < 100:
            reasons.append(confidence + ':TAIL_MASS_BELOW_100')
        if width is None or width > .01:
            reasons.append(confidence + ':VAR_INTERVAL_ABOVE_1PCT_CAPITAL')
        if cvar['upper'] - cvar['lower'] > .01:
            reasons.append(confidence + ':EMPIRICAL_CVAR_INTERVAL_ABOVE_1PCT_CAPITAL')
        if len(cells) > 1:
            old = cells[-2]['statistics']['tails'][confidence]
            if max(abs(tail[k] - old[k]) for k in ('var', 'cvar')) > .01:
                reasons.append(confidence + ':ADJACENT_CHANGE_ABOVE_1PCT_CAPITAL')
    return dict(status='MORE_PATHS_NEEDED' if reasons else 'CONDITIONAL_TOLERANCES_MET', reasons=reasons,
                cvar_qualification='empirical observed-support interval, not a distribution-free upper bound')


def run(input_data, *, sizes=(1000, 10000), seeds=(404, 405, 406), workers=1,
        slots=24, spacing_days=.5, initial_per_platform=100., size=20., resamples=199,
        names=None):
    if (not sizes or min(sizes) < 2 or tuple(sorted(set(sizes))) != tuple(sizes)
            or not seeds or len(set(seeds)) != len(seeds) or workers < 1 or slots < 1
            or spacing_days <= 0 or initial_per_platform <= 0 or size <= 0):
        raise ValueError('invalid study plan')
    basket = Basket.read(input_data)
    selected = [x for x in scenarios() if names is None or x.name in names]
    if not selected:
        raise ValueError('no scenarios selected')
    begin, cpu_begin = perf_counter(), process_time()
    output = dict(schema_version=1, evidence='ISOLATED_SCENARIO_ANALYSIS',
                  calibration=input_data.get('calibration', 'NO_EMPIRICAL_FRICTION_DISTRIBUTION_CALIBRATION'), input=input_data,
                  plan=dict(sizes=sizes, seeds=seeds, workers=workers, slots=slots,
                            spacing_days=spacing_days, initial_per_platform=initial_per_platform,
                            target_shares_per_leg=size, bootstrap_resamples=resamples),
                  rng='PCG64 / SeedSequence([seed, global_path_id]); shared stream across scenarios',
                  environment=dict(python=platform.python_version(), platform=platform.platform(),
                                   numpy=np.__version__), scenarios=[], paired_contrasts=[])
    baseline = {}
    with create_process_pool(workers) if workers > 1 else nullcontext(None) as pool:
        for friction in selected:
            by_seed = {}
            for seed in seeds:
                jobs = ((basket, friction, seed, i, slots, spacing_days, initial_per_platform, size)
                        for i in range(sizes[-1]))
                rows = list(pool.map(simulate, jobs, chunksize=chunksize_for_tasks(sizes[-1], workers))
                            if pool is not None else map(simulate, jobs))
                by_seed[seed] = rows
            cells = []
            for n in sizes:
                rows = [r for seed in seeds for r in by_seed[seed][:n]]
                cells.append(dict(n_per_seed=n, statistics=summarize(rows, resamples=resamples, seed=seeds[0])))
            seed_cells = [dict(seed=seed, statistics=summarize(rows, resamples=resamples, seed=seed))
                          for seed, rows in by_seed.items()]
            output['scenarios'].append(dict(parameters=asdict(friction), tiers=cells, seeds=seed_cells,
                                            precision=precision(cells)))
            if friction.name == 'baseline':
                baseline = by_seed
            elif baseline:
                delta = [r['terminal_return'] - b['terminal_return'] for seed in seeds
                         for r, b in zip(by_seed[seed], baseline[seed])]
                base_mean = np.mean([r['terminal_return'] for rows in baseline.values() for r in rows])
                mean = cells[-1]['statistics']['returns']['mean']
                output['paired_contrasts'].append(dict(scenario=friction.name,
                    return_difference=distribution(delta), mean_difference_mc_se=float(np.std(delta, ddof=1) / np.sqrt(len(delta))),
                    economic_value_retention=mean / float(base_mean) if base_mean > 0 else None,
                    denominator='baseline mean terminal return on same initial capital and input basket'))
    output['elapsed_seconds'] = perf_counter() - begin
    output['parent_cpu_seconds'] = process_time() - cpu_begin
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--sizes', type=int, nargs='+', default=[1000, 10000])
    parser.add_argument('--seeds', type=int, nargs='+', default=[404, 405, 406])
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--slots', type=int, default=24)
    parser.add_argument('--resamples', type=int, default=199)
    parser.add_argument('--scenarios', nargs='+')
    args = parser.parse_args()
    result = run(json.loads(args.input.read_text()), sizes=tuple(args.sizes), seeds=tuple(args.seeds),
                 workers=args.workers, slots=args.slots, resamples=args.resamples, names=args.scenarios)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
    print(json.dumps(dict(output=str(args.output), elapsed_seconds=result['elapsed_seconds'])))


if __name__ == '__main__':
    main()
