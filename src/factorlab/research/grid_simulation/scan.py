"""Exact supplied-path static-grid scan reductions and matched controls."""
from decimal import Decimal
from pathlib import Path

import numpy as np

from factorlab.research.grid_simulation import BatchGridConfig, COLUMNS, simulate
from factorlab.research.monte_carlo import _loss_tail
from factorlab.strategies.grid import GridConfig, GridStrategy
from factorlab.strategies.grid_execution import GridRules


METRICS = ('net_return', 'maximum_drawdown', 'fills', 'maximum_committed',
           'mean_committed', 'maximum_inventory', 'mean_exposure', 'maximum_exposure',
           'turnover', 'fees', 'slippage', 'terminal_inventory')


def build_configuration(definition):
    config = BatchGridConfig(
        GridConfig(**definition['grid']),
        GridRules(**{key: Decimal(value) for key, value in definition['rules'].items()}),
        **{key: Decimal(definition[key])
           for key in ('capital', 'fee_rate', 'slippage', 'capacity')},
    )
    if config.capital != Decimal('1000'):
        raise ValueError('MC-GRID-OPT-01 requires capital 1000')
    if (Decimal(str(config.grid.fee_bps)) != config.fee_rate * 10000
            or Decimal(str(config.grid.slippage_bps)) != config.slippage * 10000):
        raise ValueError('GridConfig and batch costs must agree')
    GridStrategy(config.grid)
    config.packed(4096)
    return config


def reduce_paths(result, prices, config):
    """Reduce exact observation traces, including t=0, before releasing the batch."""
    trace = result.trace
    column = {key: trace[:, :, i] for i, key in enumerate(COLUMNS)}
    inventory = column['inventory']
    exposure = inventory * prices
    if result.fills is None:
        if config.fee_rate <= 0:
            raise ValueError('turnover reduction without fills requires positive proportional fees')
        turnover = column['total_fees'][:, -1] / float(config.fee_rate)
    else:
        turnover = np.asarray([sum(row[4] * row[5] for row in fills) for fills in result.fills])
    return np.column_stack((
        column['equity'][:, -1] / float(config.capital) - 1,
        column['maximum_drawdown'][:, -1], column['fills'][:, -1],
        column['committed'].max(axis=1), column['committed'].mean(axis=1),
        inventory.max(axis=1), exposure.mean(axis=1), exposure.max(axis=1),
        turnover, column['total_fees'][:, -1], column['total_slippage'][:, -1], inventory[:, -1]))


def passive_paths(prices, config, *, endowed=False):
    """R06 fixed-first-close LIMIT control, or exactly matched endowed holdings.

    The fixed target is one static order, admitted at t=0 and executable only
    from t=1. No risk exits or forced terminal liquidation apply to holdings.
    """
    from decimal import Decimal, ROUND_FLOOR
    r, g = config.rules, config.grid
    capital = float(config.capital)
    quantity = float(Decimal(g.initial_inventory if endowed else g.quantity) * r.quantity_unit)
    n, steps = prices.shape
    fee_rate, slip = float(config.fee_rate), float(config.slippage)
    if endowed:
        position = np.full_like(prices, quantity)
        basis = np.full_like(prices, quantity * g.initial_price)
        cash = capital - basis
        committed = basis
        fills = turnover = fees = slippage = np.zeros(n)
    else:
        limit = float((Decimal(str(g.initial_price)) * (1 + config.slippage) / r.tick_size
                       ).to_integral_value(rounding=ROUND_FLOOR) * r.tick_size)
        minimum = float(max(r.min_quantity, Decimal(g.minimum_quantity) * r.quantity_unit))
        if (quantity < minimum or quantity * limit < float(r.min_notional)
                or quantity * limit * (1 + fee_rate) > min(capital, g.max_cash_committed)):
            quantity = 0.
        execution = prices * (1 + slip)
        eligible = execution <= limit
        eligible[:, 0] = False
        target_steps = int(round(quantity / float(r.step_size)))
        capacity_steps = int(config.capacity / r.step_size)
        filled_steps = np.minimum(target_steps, np.cumsum(eligible, axis=1) * capacity_steps)
        position = filled_steps * float(r.step_size)
        increments = np.diff(filled_steps, axis=1, prepend=0) * float(r.step_size)
        notional = increments * execution
        basis = np.cumsum(notional, axis=1)
        fee = notional * fee_rate
        cash = capital - basis - np.cumsum(fee, axis=1)
        # The full order was collateralized at its upper execution limit at t=0.
        committed = basis + (quantity - position) * limit * (1 + fee_rate)
        fills = np.sum(increments > 0, axis=1)
        turnover = notional.sum(axis=1)
        fees = fee.sum(axis=1)
        slippage = np.sum(increments * prices * slip, axis=1)
    exposure = position * prices
    equity = cash + exposure
    drawdown = 1 - equity / np.maximum.accumulate(equity, axis=1)
    return np.column_stack((equity[:, -1] / capital - 1, drawdown.max(axis=1), fills,
        committed.max(axis=1), committed.mean(axis=1), position.max(axis=1),
        exposure.mean(axis=1), exposure.max(axis=1), turnover, fees, slippage, position[:, -1]))


def summarize(values):
    columns = dict(zip(METRICS, values.T))
    loss = -columns['net_return']
    output = {name: {'mean': float(v.mean()), 'quantiles': {
        str(q): float(np.quantile(v, q)) for q in (0, .5, .95, .99, 1)}}
        for name, v in columns.items()}
    output.update(n=len(values), loss_probability=float(np.mean(loss > 0)),
                  fill_probability=float(np.mean(columns['fills'] > 0)),
                  cvar95=float(_loss_tail(loss, .95)[1]),
                  cvar99=float(_loss_tail(loss, .99)[1]))
    deployed = columns['mean_committed'].mean()
    output['profit_per_mean_committed'] = (
        float(columns['net_return'].mean() * 1000 / deployed) if deployed > 0 else None)
    return output


def paired(candidate, control):
    if candidate.shape != control.shape:
        raise ValueError('paired results must have matching path identities and metrics')
    difference = candidate - control
    return {key: {'mean_difference': float(v.mean()),
                  'path_standard_error': float(v.std(ddof=1) / np.sqrt(len(v))) if len(v) > 1 else None}
            for key, v in zip(METRICS, difference.T)}


def evaluate_prices(prices, config, *, backend, batch_size):
    """Evaluate one frozen batch with the existing grid and matched controls."""
    result = simulate(prices, config, backend=backend, trace=True,
                      batch_size=batch_size, collect_fills=False)
    metrics = reduce_paths(result, prices, config)
    del result
    return (metrics, passive_paths(prices, config),
            passive_paths(prices, config, endowed=True))


def run_scan(output, *, configs, price_batches, paths, batch_size, backend='cpu',
             output_level=None):
    """Evaluate candidates with exact compact metrics; only summary is available."""
    from factorlab.experiments.research_tasks import output_policy
    policy = output_policy(output_level) if output_level is not None else None
    output = Path(output)
    keys = ['cash', *[name for key, _ in configs for name in (key, key + '-hold', key + '-endowed')]]
    if 'baseline' not in dict(configs) or len(keys) != len(set(keys)):
        raise ValueError('a baseline and non-colliding candidate/control IDs are required')
    arrays = {key: np.lib.format.open_memmap(output / f'{key}.npy', mode='w+',
              dtype='float64', shape=(paths, len(METRICS))) for key in keys}
    arrays['cash'][:] = 0
    for begin, prices in price_batches:
        for key, config in configs:
            values = evaluate_prices(prices, config, backend=backend, batch_size=batch_size)
            for name, value in zip((key, key + '-hold', key + '-endowed'), values):
                arrays[name][begin:begin + len(prices)] = value
    for array in arrays.values():
        array.flush()
    baseline = arrays['baseline']
    return dict(**({'output_policy': policy} if policy is not None else {}),
        metrics=list(METRICS), paths=paths,
        summaries={key: summarize(array) for key, array in arrays.items()},
        paired_vs_baseline={key: paired(arrays[key], baseline) for key, _ in configs},
        paired_vs_controls={key: {control: paired(arrays[key], arrays[other])
            for control, other in (('cash', 'cash'), ('hold', key + '-hold'),
                                   ('endowed', key + '-endowed'))} for key, _ in configs})
