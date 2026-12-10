"""Frozen historical strategies on shared, reconstructed market paths."""
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
from time import perf_counter

import numpy as np

from factorlab.dataset.identity import frame_hash
from factorlab.experiments.research_resources import peak_rss_bytes as _peak_rss_bytes
from factorlab.experiments.strategy_workloads import load_strategy_inputs, _write_json
from factorlab.metrics.robustness import holm_adjust
from factorlab.research.external_validation.replay import (
    FactorLabIndependentBacktester, build_signal_provider,
)
from factorlab.research.permutation import (
    EMPIRICAL_TIE_ATOL, EMPIRICAL_TIE_RTOL, empirical_report, permute_market,
)

from factorlab.experiments.research_contracts import PERMUTATION_VARIANTS as VARIANTS
_WORKER = None


def _initialize(definition, market, output, output_level):
    global _WORKER
    _WORKER = (definition, market, Path(output), output_level)


def _statistics(returns):
    returns = np.asarray(returns, dtype=float)
    wealth = np.r_[1., np.cumprod(1. + returns)]
    drawdown = 1. - wealth / np.maximum.accumulate(wealth)
    return dict(net_return=float(wealth[-1] - 1.),
                negative_max_drawdown=-float(drawdown.max()))


def _replay(definition, market, output, output_level):
    window = definition['window']
    statistics, evidence = {}, {}
    for version in definition['strategies']:
        provider = build_signal_provider(version, market, package_dir=Path(__file__).parent,
                                         omit_sndk=window['default_omit_sndk'])
        result = FactorLabIndependentBacktester(**definition['execution']).run(
            provider, market, window_name=window['name'], start=window['start'],
            end=window['end'], output_level='full' if output_level == 'full' else 'standard')
        for name, value in _statistics(result.daily.net_daily).items():
            statistics[version + ':' + name] = value
        evidence[version] = dict(summary=result.summary, accounting_audit=result.accounting_audit,
                                signal_source=result.signal_source)
        if output_level != 'summary':
            destination = output / version
            destination.mkdir(parents=True)
            for name in ('daily', 'fills', 'orders'):
                getattr(result, name).to_parquet(destination / (name + '.parquet'))
            if output_level == 'full':
                result.targets.to_parquet(destination / 'targets.parquet')
    sessions = market.close.index
    sessions = sessions[(sessions >= window['start']) & (sessions <= window['end'])]
    benchmark = market.benchmark_close.pct_change(fill_method=None).reindex(sessions)
    if benchmark.isna().any():
        raise ValueError('Benchmark requires a valid preceding close on every evaluation session')
    for name, value in _statistics(benchmark).items():
        statistics['benchmark:' + name] = value
    for version in definition['strategies']:
        statistics[version + ':paired_excess_return'] = (
            statistics[version + ':net_return'] - statistics['benchmark:net_return'])
    return statistics, evidence


def _path(job):
    variant, path_id, seed = job
    definition, original, output, output_level = _WORKER
    started = perf_counter()
    stage = 'construction'
    try:
        market = permute_market(original, seed=seed, path_id=path_id, variant=variant,
                                start=definition['window']['start'], end=definition['window']['end'])
        stage = 'replay'
        statistics, evidence = _replay(definition, market, output / variant / str(path_id), output_level)
        row = dict(path_id=path_id, variant=variant, status='completed',
                   statistics=statistics, evidence=evidence)
    except Exception as error:
        row = dict(path_id=path_id, variant=variant, status='failed', stage=stage,
                   error_type=type(error).__name__, reason=str(error), statistics={})
    row.update(wall_seconds=perf_counter() - started, peak_rss_bytes=_peak_rss_bytes())
    return row


def run_permutation_replay(definition_path, data_path, output, *, paths=100, seed=1729,
                           workers=1, null_variants=VARIANTS, output_level='summary'):
    """Run a prespecified family; failures remain in the path ledger and family."""
    if type(paths) is not int or paths < 1 or type(workers) is not int or workers < 1:
        raise ValueError('paths and workers must be positive integers')
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError('seed must be uint32')
    if (not null_variants or len(set(null_variants)) != len(null_variants)
            or set(null_variants) - set(VARIANTS)):
        raise ValueError('null_variants must be unique registered hypotheses')
    if output_level not in ('summary', 'standard', 'full'):
        raise ValueError('Unsupported output level')
    definition, market = load_strategy_inputs(definition_path, data_path)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    started = perf_counter()
    observed, evidence = _replay(definition, market, output / 'observed', output_level)
    baseline_seconds = perf_counter() - started
    jobs = [(variant, path_id, seed) for variant in null_variants for path_id in range(paths)]
    started = perf_counter()
    if workers == 1:
        _initialize(definition, market, output, output_level)
        rows = list(map(_path, jobs))
    else:
        with ProcessPoolExecutor(max_workers=workers, initializer=_initialize,
                                 initargs=(definition, market, str(output), output_level)) as pool:
            rows = list(pool.map(_path, jobs, chunksize=1))
    elapsed = perf_counter() - started
    reports = {variant: empirical_report(observed,
        [row for row in rows if row['variant'] == variant], seed=seed,
        null_hypothesis=variant, requested_paths=paths) for variant in null_variants}
    # A fixed family includes both nulls, all candidates and the declared controls.
    family = [(variant, statistic) for variant in null_variants for statistic in observed]
    p_values = []
    for variant, statistic in family:
        valid = [row['statistics'][statistic] for row in rows
                 if row['variant'] == variant and row['status'] == 'completed']
        p_values.append((1 + sum(value > observed[statistic] or np.isclose(
            value, observed[statistic], rtol=EMPIRICAL_TIE_RTOL, atol=EMPIRICAL_TIE_ATOL)
            for value in valid)) / (paths + 1)
                        if len(valid) == paths else None)
    available = [(index, p) for index, p in enumerate(p_values) if p is not None]
    corrected = holm_adjust([p for _, p in available], family_size=len(family)) if available else []
    adjustments = {index: float(p) for (index, _), p in zip(available, corrected)}
    result = dict(schema_version=1, window_role='HISTORICAL_REUSE',
        status='complete' if all(row['status'] == 'completed' for row in rows) else 'incomplete',
        definition=definition,
        financial_semantics=dict(
            units='provider-adjusted OHLC and volume units; no separate dividend credits',
            corporate_actions='no raw split/dividend event stream is applied',
            calendar='original observed sessions and OHLCV missing slots',
            benchmark='frictionless total-return index; not an executable cost-matched portfolio',
            warmup='unchanged pre-evaluation history; each support segment starts at a real anchor',
            strategy_selection='frozen rules and hyperparameters; no pathwise optimization'),
        tie_tolerance=dict(rtol=EMPIRICAL_TIE_RTOL, atol=EMPIRICAL_TIE_ATOL),
        code_identity={str(path.relative_to(Path(__file__).parents[1])):
            hashlib.sha256(path.read_bytes()).hexdigest()
            for path in [Path(__file__),
                Path(__file__).parents[1] / 'research/permutation.py',
                Path(__file__).parents[1] / 'research/external_validation/replay.py',
                *[Path(__file__).parents[1] / ('strategies/' + module + '.py')
                  for module in sorted({'v69_native' if version == 'v69' else 'v179_v182_native'
                                        for version in definition['strategies']})]]},
        input_identity={
            name: frame_hash(getattr(market, name).rename_axis('date').reset_index())
            for name in ('close', 'opening', 'high', 'low', 'volume', 'benchmark_close')},
        observed=observed, observed_evidence=evidence, null_reports=reports, paths=rows,
        family=[dict(null=variant, statistic=statistic, raw_p=p_values[index],
                     holm_p=adjustments.get(index), direction='greater')
                for index, (variant, statistic) in enumerate(family)],
        performance=dict(baseline_seconds=baseline_seconds, simulation_seconds=elapsed,
                         seconds_per_path=elapsed / len(rows), workers=workers,
                         main_peak_rss_bytes=_peak_rss_bytes(),
                         maximum_worker_peak_rss_bytes=max(row['peak_rss_bytes'] for row in rows)),
        seed=seed, requested_paths_per_null=paths,
        output_policy=dict(level=output_level, complete_audit=output_level == 'full'))
    _write_json(output / 'result.json', result)
    return result
