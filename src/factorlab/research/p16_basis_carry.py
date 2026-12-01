"""Frozen basis selection over the existing prefunded-wallet execution lifecycle."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .multi_mechanism_execution import replay


VARIANTS = ('candidate', 'funding_only', 'basis_only')


def signals(spot, perpetual, funding, eligible, start, end, variant='candidate',
            holding_hours=72, lookback_hours=168, hedges=5, leg_fraction=.4):
    """Open-labelled completed bars signal the following open; eligibility is supplied PIT."""
    if variant not in VARIANTS:
        raise ValueError('unknown frozen basis variant')
    symbols = sorted(spot)
    if set(symbols) != set(perpetual) or set(symbols) != set(funding):
        raise ValueError('paired spot, perpetual and funding universes required')
    grid = spot[symbols[0]].index
    if any(not spot[s].index.equals(grid) or not perpetual[s].index.equals(grid) for s in symbols):
        raise ValueError('paired bars must share the same hourly UTC grid')
    if not isinstance(grid, pd.DatetimeIndex) or grid.tz is None or not grid.is_unique or not grid.is_monotonic_increasing:
        raise ValueError('unique ordered timezone-aware bars required')
    if not (grid.to_series().diff().dropna() == pd.Timedelta(hours=1)).all():
        raise ValueError('basis lifecycle requires an hourly grid')
    if not eligible.index.equals(grid) or set(eligible.columns) != set(symbols) or eligible.isna().any().any():
        raise ValueError('explicit complete causal eligibility mask required')
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    decisions = pd.date_range(start - pd.Timedelta(hours=1), end - pd.Timedelta(hours=1),
                              freq=f'{holding_hours}h')
    columns = [f'{leg}:{s}' for s in symbols for leg in ('spot', 'perp')]
    weights = pd.DataFrame(0., index=decisions, columns=columns)
    selections = []
    events = {s: f.assign(timestamp=pd.to_datetime(f.timestamp, utc=True)).sort_values('timestamp')
              for s, f in funding.items()}
    for timestamp in decisions:
        if timestamp not in grid:
            raise ValueError('decision warmup bar is missing')
        cutoff = timestamp + pd.Timedelta(hours=1)
        scores = []
        for s in symbols:
            if not bool(eligible.at[timestamp, s]):
                continue
            spot_close, perp_close = float(spot[s].at[timestamp, 'close']), float(perpetual[s].at[timestamp, 'close'])
            if not spot_close > 0 or not perp_close > 0:
                raise ValueError('eligible pair lacks positive completed closes')
            basis = perp_close / spot_close - 1
            f = events[s]
            observed = f.loc[(f.timestamp >= cutoff - pd.Timedelta(hours=lookback_hours)) & (f.timestamp < cutoff)]
            if observed.empty:
                continue
            if not np.isfinite(observed.rate.to_numpy(dtype=float)).all():
                raise ValueError('observed trailing funding contains missing or nonfinite rates')
            rate = float(observed.rate.sum())
            if variant != 'basis_only' and rate <= 0:
                continue
            if variant != 'funding_only' and basis <= 0:
                continue
            scores.append((basis if variant == 'basis_only' else rate, s))
        ranked = sorted(scores, key=lambda item: (-item[0], item[1]))
        boundary_tie = len(ranked) > hedges and ranked[hedges-1][0] == ranked[hedges][0]
        selected = [s for _, s in ranked[:hedges]]
        if len(selected) < hedges or boundary_tie:
            selected = []
        for s in selected:
            weights.at[timestamp, f'spot:{s}'] = leg_fraction / hedges
            weights.at[timestamp, f'perp:{s}'] = -leg_fraction / hedges
        selections.append(dict(timestamp=timestamp, symbols=selected))
    return weights, selections


def run(spot, perpetual, funding, spot_rules, perpetual_rules, eligible, start, end,
        variant='candidate', *, capital=10000, spot_capital=5000, fee_rate=.0005,
        slippage_bps=3, participation=.01, fill_ratio=1., liquidate_terminal=True,
        delay_bars=0, reserve_policy=None):
    """Replay [start, end) with separate wallets and explicit hedge mismatch."""
    weights, selections = signals(spot, perpetual, funding, eligible, start, end, variant)
    bars = {f'spot:{s}': frame for s, frame in spot.items()}
    bars.update({f'perp:{s}': frame for s, frame in perpetual.items()})
    rules = {f'spot:{s}': row for s, row in spot_rules.items()}
    rules.update({f'perp:{s}': row for s, row in perpetual_rules.items()})
    settlements = {f'perp:{s}': frame for s, frame in funding.items()}
    last_open = pd.Timestamp(end) - pd.Timedelta(hours=1)
    result = replay(bars, weights, settlements, rules, start, last_open, capital=capital,
        fee_rate=fee_rate, slippage_bps=slippage_bps, participation=participation,
        fill_ratio=fill_ratio, allow_short=True, allow_missing=True,
        delay_bars=delay_bars, reserve_policy=reserve_policy,
        output_level='full', liquidate_terminal=liquidate_terminal,
        spot_symbols=[f'spot:{s}' for s in spot], spot_capital=spot_capital)
    result['selections'] = selections
    result['weights'] = weights
    inventory = {}
    mismatch = []
    for row in result['fills'].to_dict('records'):
        leg, asset = row['symbol'].split(':', 1)
        inventory[row['symbol']] = inventory.get(row['symbol'], 0.) + row['quantity'] * (1 if row['side'] == 'BUY' else -1)
        mismatch.append(dict(timestamp=row['timestamp'], asset=asset,
            net_underlying_quantity=inventory.get(f'spot:{asset}', 0.) + inventory.get(f'perp:{asset}', 0.)))
    result['hedge_mismatch_after_fills'] = pd.DataFrame(mismatch)
    result['capital_policy'] = dict(total_initial=capital, spot_initial=spot_capital,
        perpetual_initial=capital-spot_capital, transfers=False, borrowing=False)
    return result
