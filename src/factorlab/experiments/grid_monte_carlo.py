"""Bounded price scenarios executed by the existing Grid Paper authority."""
from datetime import timedelta
from functools import lru_cache
import json
from pathlib import Path
import os

import numpy as np
import pandas as pd

from factorlab.experiments.grid_empirical import load_hourly
from factorlab.experiments.grid_fifo import attribution
from factorlab.experiments.grid_lifecycle import lifecycle_metrics
from factorlab.research.paper import D, run_experiment
from factorlab.research.monte_carlo import MonteCarloInput, _loss_tail
from factorlab.trading.contracts import Market

SCENARIO = 'CLOSE_ONLY_SCENARIO'
QUANTILES = (.01, .05, .5, .95, .99)


def _peak_rss_bytes():
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ('PeakWorkingSetSize', 'WorkingSetSize',
                'QuotaPeakPagedPoolUsage', 'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]
        value = Counters()
        value.cb = ctypes.sizeof(value)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        api = ctypes.WinDLL('psapi', use_last_error=True).GetProcessMemoryInfo
        api.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not api(kernel.GetCurrentProcess(), ctypes.byref(value), value.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        return value.PeakWorkingSetSize
    import resource
    import sys
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == 'darwin' else 1024)


def historical_input(snapshot, as_of, initial_price):
    """Use snapshot acquisition as conservative availability for every return."""
    bars, identity = load_hourly(snapshot)
    cutoff = pd.Timestamp(as_of)
    acquired = pd.Timestamp(identity['acquired_at'])
    if cutoff.tzinfo is None or acquired > cutoff:
        raise ValueError('as_of must be timezone-aware and no earlier than snapshot acquisition')
    manifest = json.loads((Path(snapshot) / 'manifest.json').read_text())
    times = pd.to_datetime([b['time'] for b in bars], utc=True) + pd.Timedelta(hours=1)
    prices = np.asarray([b['close'] for b in bars], dtype=float)
    if times[-1] > cutoff:
        raise ValueError('historical observations exceed as_of')
    returns = prices[1:] / prices[:-1] - 1
    logs = np.log1p(returns)
    volatility = float(logs.std(ddof=1))
    drift = float(logs.mean() + .5 * volatility ** 2)
    available = np.maximum(times[1:].tz_localize(None).to_numpy(), acquired.tz_convert('UTC').tz_localize(None).to_datetime64())
    inputs = MonteCarloInput(weights=[1.], drift=[drift], volatility=[volatility],
        historical_returns=returns[:, None], timestamps=times[1:].tz_localize(None).to_numpy(),
        available_at=available, as_of=cutoff.tz_convert('UTC').tz_localize(None).to_datetime64(),
        assets=(identity['instrument_id'],), initial_prices=[initial_price])
    receipt = dict(data_version=identity['data_version'], bars_sha256=identity['bars_sha256'],
        source=manifest['source'], acquired_at=identity['acquired_at'], as_of=cutoff.isoformat(),
        observations=[times[1].isoformat(), times[-1].isoformat()], returns=len(returns),
        time_unit='hour', dt=1, gbm_estimator='sample log-return mean + half sample variance; ddof=1 volatility',
        drift=drift, volatility=volatility, initial_price=initial_price,
        price_anchor='frozen Grid initial price; historical returns, not historical price levels',
        availability='max(observation close, snapshot acquisition); not retrospective research availability')
    return inputs, receipt


@lru_cache(maxsize=64)
def _hourly_utc_timestamps(start: str, count: int) -> tuple[str, ...]:
    ts = pd.Timestamp(start)
    if ts.tzinfo is None:
        raise ValueError('scenario start requires UTC timezone')
    base = ts.tz_convert('UTC').to_pydatetime()
    step = timedelta(hours=1)
    return tuple((base + step * i).isoformat() for i in range(count))


def close_bars(prices, start):
    times = _hourly_utc_timestamps(str(start), len(prices))
    return [dict(id=f'step-{i}', time=t, price=float(p),
                 close=float(p), completed_bar=True) for i, (t, p) in enumerate(zip(times, prices))]


def evaluate_path(prices, *, start, config, rules, capacity, output, execution, research_wal=True,
                  grid_factory=None, provenance=None, accounting_evidence=False,
                  account_id='research-grid'):
    """Persist one auditable temporary account; aggregate before disposal."""
    output = Path(output)
    run_experiment(output, bars=close_bars(prices, start), config=config, rules=rules,
        capital=execution['capital'], fee_rate=D(execution['costs']['fee_rate']),
        slippage=D(execution['costs']['slippage']), interval='1h',
        market=Market(execution['market']), instrument_id=execution['instrument_id'],
        scenario=SCENARIO, synthetic_capacity=capacity, research_wal=research_wal, provenance=provenance,
        account_id=account_id,
        **({'grid_factory': grid_factory} if grid_factory is not None else {}))
    result = json.loads((output / 'result.json').read_text())
    nav = pd.read_csv(output / 'daily.csv')
    fifo = attribution(output)['summary']
    life = lifecycle_metrics(output)
    metrics = dict(initial_capital=float(execution['capital']), terminal_nav=float(fifo['final_equity']), maximum_drawdown=float(nav.drawdown.max()),
        terminal_inventory=float(fifo['residual_inventory']), max_inventory=float(nav.inventory.max()),
        inventory_mean_age_hours=life['inventory_mean_age_hours'],
        inventory_max_age_hours=life['inventory_max_age_hours'], position_hours=life['position_hours'],
        residual_inventory_pnl=float(fifo['residual']['net']),
        residual_inventory_loss=max(0., -float(fifo['residual']['net'])),
        completed_cycle_net=float(fifo['completed_cycle']['net']), grid_cycles=fifo['grid_cycles'],
        normal_sell_net=float(fifo['normal_sell']['net']), risk_exit_net=float(fifo['risk_exit']['net']),
        fees=float(fifo['actual_fees']), slippage=float(fifo['actual_slippage']),
        reconciliation_residual=float(fifo['reconciliation_residual']),
        exit_triggers=life['exit_triggers'], exit_orders_unfilled=life['exit_orders_unfilled'],
        exit_partial_or_unfilled=sum(o['purpose'] == 'RISK_EXIT' and o['status'] not in {'FILLED', 'CANCELED', 'REJECTED'}
            for o in result['orders'].values()), final_state=life['final_state'], fills=result['fills'])
    if accounting_evidence:
        # Compare cash/equity on the same float boundary as the Paper export.
        metrics.update(
            terminal_cash=result['final']['cash'],
            terminal_price=result['final']['close'],
            valuation_adjustment=float(fifo['valuation_adjustment']),
            nav_residual=result['final']['equity'] - float(fifo['final_equity']),
            inventory_residual=result['final']['inventory'] - float(fifo['residual_inventory']),
        )
    return metrics


def distribution(rows, confidence=.95):
    terminals = np.asarray([r['terminal_nav'] for r in rows])
    capitals = np.asarray([r['initial_capital'] for r in rows])
    var, cvar = _loss_tail(1 - terminals / capitals, confidence)
    numeric = ('terminal_nav', 'maximum_drawdown', 'terminal_inventory', 'max_inventory',
        'inventory_mean_age_hours', 'residual_inventory_loss', 'completed_cycle_net', 'fees', 'slippage')
    return dict(paths=len(rows), var=var, cvar=cvar, confidence=confidence,
        loss_probability=float(np.mean(terminals < capitals)),
        quantiles={key: {str(q): float(np.quantile([r[key] for r in rows], q)) for q in QUANTILES}
                   for key in numeric})


def stress_paths(initial, steps):
    """Deterministic price stress inputs, excluded from stochastic probabilities."""
    x = np.linspace(0, 1, steps + 1)
    return {
        'continuous_decline': initial * (1 - .4*x),
        'slow_decline': initial * (1 - .15*x),
        'low_volatility': initial * (1 + .001*np.sin(12*np.pi*x)),
        'range_then_gap': initial * np.where(x < .75, 1 + .02*np.sin(16*np.pi*x), .7),
        'insufficient_rebound': initial * np.interp(x, [0, .6, 1], [1, .65, .78]),
        'fast_reversal': initial * np.interp(x, [0, .45, .55, 1], [1, .85, 1.12, 1]),
    }


