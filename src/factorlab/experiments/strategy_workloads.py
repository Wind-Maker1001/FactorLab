"""Portable numeric inputs for the existing independent replay and Tier-2 engines."""
from dataclasses import asdict
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.research.external_validation.config import DEFAULT_TICKERS
from factorlab.research.external_validation.replay import (
    MarketPanel, FactorLabIndependentBacktester, build_signal_provider, load_market_panel,
)

_FIELDS = ('close', 'opening', 'high', 'low', 'volume')
_EXECUTION = {'initial_capital', 'fee_rate', 'slippage_bps', 'rebalance_deadband',
              'volume_cap_ratio', 'fill_ratio', 'execution_delay_days', 'open_price_mode', 'gross_cap'}
MODELS = ('corr_gbm', 'sync_mbb', 'regime_cond_bootstrap', 'down_jump_stress',
          'corr_shock_stress', 'student_t_garch')


def validate_strategy_parameters(entry, parameters):
    """Validate the registered adapter controls before loading history or fitting."""
    allowed = ({'output_level'} if entry == 'strategy_replay' else
               {'paths', 'steps', 'seed', 'workers', 'model', 'block_size', 'output_level'})
    if entry not in {'strategy_replay', 'tier2_mc'} or set(parameters) - allowed:
        raise ValueError('Unregistered strategy workload parameters')
    level = parameters.get('output_level', 'full' if entry == 'strategy_replay' else 'summary')
    if level not in ('summary', 'standard', 'full') or (entry == 'tier2_mc' and level != 'summary'):
        raise ValueError('Tier-2 supports compact summary only; replay supports summary, standard, full')
    for key in ('paths', 'steps', 'workers', 'block_size'):
        if key in parameters and (type(parameters[key]) is not int or parameters[key] < 1):
            raise ValueError(key + ' must be a positive integer')
    if 'seed' in parameters and (type(parameters['seed']) is not int or not 0 <= parameters['seed'] < 2**32):
        raise ValueError('seed must be uint32')
    if parameters.get('model', 'sync_mbb') not in MODELS:
        raise ValueError('Unregistered Tier-2 model')


def _write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def save_market_inputs(market, window, output, *, strategies=('v69', 'v179', 'v182'),
                       execution=None, calibration=None):
    """Export a prepared panel without Python sources or machine-local path references."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    definition = dict(schema_version=1, tickers=list(market.tickers),
                      window={key: value for key, value in asdict(window).items()
                              if key not in ('market_subdir', 'benchmark_file')},
                      strategies=list(strategies), execution=execution or {},
                      calibration=calibration or dict(start=window.start, end=window.end,
                                                      include_sndk=False))
    _write_json(output / 'definition.json', definition)
    np.savez(output / 'market.npz', dates=market.close.index.to_numpy(dtype='datetime64[ns]'),
             benchmark_dates=market.benchmark_close.index.to_numpy(dtype='datetime64[ns]'),
             benchmark=market.benchmark_close.to_numpy(dtype=np.float64),
             **{key: getattr(market, key).to_numpy(dtype=np.float64) for key in _FIELDS})
    return dict(definition='definition.json', data='market.npz')


def prepare_market_inputs(package_dir, window, output, **kwargs):
    """Prepare genuine package parquet history with the existing frozen-panel loader."""
    return save_market_inputs(load_market_panel(Path(package_dir), window), window, output, **kwargs)


def load_strategy_inputs(definition_path, data_path):
    definition = json.loads(Path(definition_path).read_text(encoding='utf-8'))
    if set(definition) != {'schema_version', 'tickers', 'window', 'strategies', 'execution', 'calibration'} or definition['schema_version'] != 1:
        raise ValueError('Unsupported strategy input definition')
    if definition['tickers'] != list(DEFAULT_TICKERS):
        raise ValueError('Strategy workloads require the existing eight-ticker contract')
    window = definition['window']
    if set(window) != {'name', 'start', 'end', 'window_role', 'default_omit_sndk'}:
        raise ValueError('Unsupported historical window fields')
    if not definition['strategies'] or len(set(definition['strategies'])) != len(definition['strategies']) or set(definition['strategies']) - {'v69', 'v179', 'v182'}:
        raise ValueError('Unregistered strategy')
    if set(definition['execution']) - _EXECUTION:
        raise ValueError('Unsupported execution parameters')
    calibration = definition['calibration']
    if set(calibration) != {'start', 'end', 'include_sndk'} or type(calibration['include_sndk']) is not bool:
        raise ValueError('Unsupported calibration fields')
    for bounds in (window, calibration):
        if pd.Timestamp(bounds['start']) > pd.Timestamp(bounds['end']):
            raise ValueError('Reversed history bounds')
    with np.load(data_path, allow_pickle=False) as archive:
        if set(archive.files) != {*_FIELDS, 'dates', 'benchmark_dates', 'benchmark'}:
            raise ValueError('Unexpected market arrays')
        dates = pd.DatetimeIndex(archive['dates'])
        benchmark_dates = pd.DatetimeIndex(archive['benchmark_dates'])
        if not dates.is_unique or not dates.is_monotonic_increasing or not benchmark_dates.is_unique or not benchmark_dates.is_monotonic_increasing:
            raise ValueError('Market dates must be unique and increasing')
        frames = {}
        for key in _FIELDS:
            values = archive[key]
            if values.shape != (len(dates), len(DEFAULT_TICKERS)) or values.dtype.kind != 'f':
                raise ValueError('Market panel dimensions or numeric type differ')
            frames[key] = pd.DataFrame(values, index=dates, columns=DEFAULT_TICKERS)
        benchmark = pd.Series(archive['benchmark'], index=benchmark_dates, name='close')
    market = MarketPanel(DEFAULT_TICKERS, benchmark_close=benchmark,
                         source_dir='portable:market.npz', benchmark_path='portable:market.npz', **frames)
    return definition, market


def run_strategy_replay(definition_path, data_path, output, *, output_level='full'):
    validate_strategy_parameters('strategy_replay', dict(output_level=output_level))
    definition, market = load_strategy_inputs(definition_path, data_path)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    results = {}
    window = definition['window']
    for version in definition['strategies']:
        provider = build_signal_provider(version, market, package_dir=Path(__file__).parent,
                                         omit_sndk=window['default_omit_sndk'])
        result = FactorLabIndependentBacktester(**definition['execution']).run(
            provider, market, window_name=window['name'], start=window['start'],
            end=window['end'], output_level=output_level)
        destination = output / version
        destination.mkdir()
        if output_level != 'summary':
            for name in ('daily', 'fills', 'orders'):
                getattr(result, name).to_parquet(destination / (name + '.parquet'))
        if output_level == 'full':
            result.targets.to_parquet(destination / 'targets.parquet')
        results[version] = dict(summary=result.summary, output_policy=result.output_policy,
                                accounting_audit=result.accounting_audit,
                                sp500_metrics=result.sp500_metrics, qqq_metrics=result.qqq_metrics,
                                attribution=result.attribution.to_dict(),
                                signal_source=result.signal_source)
    _write_json(output / 'result.json', results)
    return results


def run_tier2_mc(definition_path, data_path, output, *, paths=256, steps=252,
                 seed=1729, workers=1, model='sync_mbb', block_size=20, output_level='summary'):
    """One paired-path phase, not the legacy multi-study acceptance pipeline."""
    from factorlab.research.external_validation.monte_carlo import (
        prepare_calibration_dataset, prepare_tier2_calibration,
    )
    from factorlab.research.external_validation.tier2_parallel import Tier2StudyPool
    validate_strategy_parameters('tier2_mc', dict(paths=paths, steps=steps, seed=seed,
        workers=workers, model=model, block_size=block_size, output_level=output_level))
    definition, market = load_strategy_inputs(definition_path, data_path)
    calib = prepare_calibration_dataset(market, **definition['calibration'])
    fitted = prepare_tier2_calibration(calib, block_size=block_size)
    execution = definition['execution']
    if set(execution) - {'fee_rate', 'slippage_bps', 'volume_cap_ratio'}:
        raise ValueError('Tier-2 execution supports fee_rate, slippage_bps, volume_cap_ratio only')
    with Tier2StudyPool(workers, {'history': fitted}) as pool:
        rows = pool.run('history', model, paths, seed, horizon=steps, **execution)
    result = dict(paths=rows, declared_paths=paths, successful_paths=len(rows),
                  model=model, seed=seed, horizon=steps,
                  calibration=dict(start=calib['first_date'], end=calib['last_date'], observations=calib['n_obs']),
                  output_policy=dict(level='summary', complete_audit=False,
                                     retained_evidence='paired_path_strategy_metrics'))
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    _write_json(output / 'result.json', result)
    return result
