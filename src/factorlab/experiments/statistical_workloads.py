"""Registered historical resampling and declared-search diagnostics."""
import json
import math
from pathlib import Path


def validate_statistical_parameters(entry, params):
    from factorlab.experiments.research_tasks import positive
    if params.get('output_level', 'summary') != 'summary':
        raise ValueError('Statistical workloads retain summary and exact diagnostic evidence only')
    if entry == 'stationary_bootstrap':
        length = params.get('mean_block_length', 20.0)
        positive(length, 'mean_block_length')
        if length < 1:
            raise ValueError('mean_block_length must be at least one')
    else:
        partitions = params.get('partitions', 8)
        positive(partitions, 'partitions', True)
        if partitions < 2 or partitions % 2:
            raise ValueError('partitions must be even and at least two')
        confidence = params.get('confidence', .95)
        positive(confidence, 'confidence')
        if confidence >= 1:
            raise ValueError('confidence must be below one')
        benchmark = params.get('benchmark_sharpe', 0.0)
        if isinstance(benchmark, bool) or not isinstance(benchmark, (int, float)) or not math.isfinite(benchmark):
            raise ValueError('benchmark_sharpe must be finite')


def run_stationary_bootstrap(definition_path, data_path, output, *, paths=100000,
                             steps=252, batch_size=1024, seed=1729,
                             mean_block_length=20.0, output_level='summary'):
    import numpy as np
    from factorlab.compute import ComputeConfig
    from factorlab.research.monte_carlo import MonteCarloConfig, MonteCarloInput, MonteCarloRunner
    validate_statistical_parameters('stationary_bootstrap', dict(
        mean_block_length=mean_block_length, output_level=output_level))
    definition = json.loads(Path(definition_path).read_text(encoding='utf-8'))
    with np.load(data_path, allow_pickle=False) as data:
        inputs = MonteCarloInput(**definition, historical_returns=data['returns'],
                                 timestamps=data['timestamps'], available_at=data['available_at'])
    config = MonteCarloConfig(model='stationary_bootstrap', n_paths=paths, n_steps=steps,
        batch_size=batch_size, seed=seed, mean_block_length=mean_block_length,
        compute=ComputeConfig(device='cpu'))
    result = MonteCarloRunner(config).run(inputs)
    np.savez_compressed(Path(output) / 'samples.npz', terminal_values=result.terminal_values,
                        maximum_drawdowns=result.maximum_drawdowns)
    return dict(entry='stationary_bootstrap', **result.to_dict())


def run_overfitting(definition_path, data_path, output, *, partitions=8, batch_size=128,
                    benchmark_sharpe=0.0, confidence=.95, output_level='summary'):
    import pandas as pd
    from factorlab.evaluation.overfitting import SearchEvidence, evaluate_overfitting
    from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation
    validate_statistical_parameters('overfitting', dict(partitions=partitions,
        benchmark_sharpe=benchmark_sharpe, confidence=confidence, output_level=output_level))
    definition = json.loads(Path(definition_path).read_text(encoding='utf-8'))
    path = Path(data_path)
    if path.suffix == '.csv':
        frame = pd.read_csv(path)
    elif path.suffix == '.parquet':
        frame = pd.read_parquet(path)
    else:
        raise ValueError('Overfitting returns require CSV or Parquet')
    frame['date'] = pd.to_datetime(frame['date'], errors='raise')
    context = EvaluationContext(**definition['context'])
    search = SearchEvidence(**definition['search'])
    result = evaluate_overfitting(ResearchEvaluation(context), definition.get('name', search.search_id),
        frame.set_index('date'), search=search, partitions=partitions, batch_size=batch_size,
        benchmark_sharpe=benchmark_sharpe, confidence=confidence)
    return dict(entry='overfitting', **result.to_dict())
