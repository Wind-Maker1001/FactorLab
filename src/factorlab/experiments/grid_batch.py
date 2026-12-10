"""Shared frozen-quote preparation for registered static-grid studies."""
from decimal import Decimal
import json
from pathlib import Path

import numpy as np

from factorlab.research.grid_simulation import BatchGridConfig, freeze_prices
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules


def configuration(path):
    definition = json.loads(Path(path).read_text(encoding='utf-8'))
    config = BatchGridConfig(GridConfig(**definition['grid']),
        GridRules(**{k: Decimal(v) for k, v in definition['rules'].items()}),
        fee_rate=Decimal(definition['costs']['fee_rate']),
        slippage=Decimal(definition['costs']['slippage']), capacity=Decimal(definition['capacity']))
    return definition, config


def batches(definition, size, batch_size, seed):
    rng = np.random.default_rng(seed)
    data = definition['dataset']
    steps = definition['experiment']['steps']
    for begin in range(0, size, batch_size):
        count = min(batch_size, size - begin)
        shocks = rng.normal(data['drift'] - .5*data['volatility']**2,
                            data['volatility'], (count, steps))
        prices = data['initial_price'] * np.exp(np.column_stack((np.zeros(count), shocks.cumsum(axis=1))))
        yield begin, freeze_prices(prices)


def scan_inputs(definition_path, prices_path):
    """Load an existing parameter-study definition and explicit frozen path matrix."""
    import re
    from factorlab.research.grid_simulation.scan import build_configuration
    definition = json.loads(Path(definition_path).read_text(encoding='utf-8'))
    candidates = definition['configurations']
    if not isinstance(candidates, dict) or 'baseline' not in candidates or any(
            not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', key) for key in candidates):
        raise ValueError('filesystem-safe candidate IDs including baseline are required')
    configs = [(key, build_configuration(value)) for key, value in candidates.items()]
    names = ['cash', *[name for key in candidates for name in (key, key + '-hold', key + '-endowed')]]
    if len(names) != len(set(names)):
        raise ValueError('candidate and control artifact names collide')
    prices = np.load(prices_path, mmap_mode='r', allow_pickle=False)
    if not isinstance(prices, np.ndarray) or prices.ndim != 2 or min(prices.shape) < 1 or prices.shape[1] < 2:
        raise ValueError('prices must be a nonempty NPY path-by-observation matrix including t=0')
    if prices.dtype != np.float64:
        raise ValueError('frozen paths must be float64')
    return definition, configs, prices


def run_scan(definition_path, prices_path, output, *, batch_size, output_level=None):
    """Reduce supplied frozen paths for exact metric and paired-statistic consumers.

    Explicit output_level supports summary only; omission preserves legacy output.
    Retained NPY matrices contain twelve metrics per path, not execution audits.
    """
    from factorlab.research.grid_simulation.scan import run_scan as evaluate
    definition, configs, prices = scan_inputs(definition_path, prices_path)
    def price_batches():
        for begin in range(0, len(prices), batch_size):
            batch = prices[begin:begin + batch_size]
            if not np.isfinite(batch).all() or (batch <= 0).any() or not np.array_equal(batch, freeze_prices(batch)):
                raise ValueError('prices must be positive finite six-decimal frozen quotes')
            yield begin, batch
    return dict(entry='grid_scan', definition=definition, backend='cpu',
        **evaluate(output, configs=configs, price_batches=price_batches(), paths=len(prices),
                   batch_size=batch_size, backend='cpu', output_level=output_level))
