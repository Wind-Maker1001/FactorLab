"""Frozen Grid OHLCV null replay using the existing close-quote Paper executor."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.experiments.grid_empirical import load_hourly
from factorlab.experiments.grid_paper import D, run_experiment
from factorlab.research.external_validation.replay import MarketPanel
from factorlab.research.permutation import permute_market
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules
from factorlab.trading.contracts import Market


SEMANTICS = {
    'execution': 'later-bar close quote; not intrabar OHLC matching',
    'ohlcv': 'OHLC supplied to strategy/ATR; observed volume floored before participation',
    'funding': 'NOT_SIMULATED',
    'valuation': 'trade close; no historical mark/index replay',
    'scope': 'funding-free research; not economically complete perpetual support',
}


def load_frozen_market(snapshot, frozen):
    """Require exact frozen identity; retain original historical price levels."""
    bars, identity = load_hourly(snapshot)
    manifest = json.loads((Path(snapshot) / 'manifest.json').read_text(encoding='utf-8'))
    identity['source'] = manifest['source']
    identity['liquidity'] = 'observed base volume floored before configured participation'
    for key in ('data_version', 'bars_sha256', 'acquired_at'):
        if identity[key] != frozen['dataset'][key]:
            raise ValueError(f'frozen dataset identity mismatch: {key}')
    if pd.Timestamp(identity['acquired_at']) > pd.Timestamp(frozen['as_of']):
        raise ValueError('snapshot acquired after frozen as_of')
    index = pd.DatetimeIndex([bar['time'] for bar in bars])
    symbol = identity['instrument_id']
    def frame(key):
        return pd.DataFrame({symbol: [bar[key] for bar in bars]}, index=index)
    market = MarketPanel(tickers=(symbol,), close=frame('close'), opening=frame('open'),
        high=frame('high'), low=frame('low'), volume=frame('raw_volume'),
        benchmark_close=pd.Series(np.nan, index=index), source_dir=str(Path(snapshot).resolve()),
        benchmark_path='')
    return market, identity


def replay_grid(market, frozen, *, seed, path_id, variant, start, end, data_identity=None):
    """Recompute the strategy on transformed bars in a fresh authoritative account.

    variant=None is the observed arm. start/end select the inclusive replay
    window, including the first anchored bar. No synthetic re-anchoring to the
    Monte Carlo initial price is performed.
    """
    if len(market.tickers) != 1:
        raise ValueError('Grid replay requires exactly one asset')
    if frozen['costs']['funding'] != 'NOT_SIMULATED':
        raise ValueError('Grid permutation supports funding-free research only')
    transformed = market if variant is None else permute_market(
        market, seed=seed, path_id=path_id, variant=variant, start=start, end=end)
    index = transformed.close.loc[start:end].index
    symbol = transformed.tickers[0]
    bars = []
    for i, time in enumerate(index):
        close = float(transformed.close.at[time, symbol])
        volume = float(transformed.volume.at[time, symbol])
        bars.append(dict(id=f'hour-{i}', time=time.isoformat(),
            open=float(transformed.opening.at[time, symbol]),
            high=float(transformed.high.at[time, symbol]), low=float(transformed.low.at[time, symbol]),
            close=close, price=close, volume=int(D(volume)), raw_volume=volume, completed_bar=True))
    config = GridConfig(**frozen['grid'])
    rules = GridRules(**{key: D(value) for key, value in frozen['rules'].items()})
    _, artifacts = run_experiment(None, bars=bars, config=config, rules=rules,
        capital=config.initial_cash, fee_rate=D(frozen['costs']['fee_rate']),
        slippage=D(frozen['costs']['slippage']), participation=D(frozen['capacity']),
        market=Market.BINANCE_USDM, instrument_id=symbol, interval='1h',
        data_identity=data_identity, in_memory_store=True, return_artifacts=True)
    result = artifacts['result']
    return dict(path_id=path_id, seed=seed, variant=variant, semantics=dict(SEMANTICS),
        statistics=dict(net_return=float(result['final']['equity']) / config.initial_cash - 1,
                        max_drawdown=result['totals']['max_drawdown']),
        result=result, artifacts=artifacts)


def read_frozen(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))
