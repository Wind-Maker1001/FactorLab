"""Prepare a conditional BTC/ETH price-return allocation study from pinned bars."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.research.data_versions import DataVersionStore, read_partition


def prepare(root, version, output, commit):
    started = perf_counter()
    manifest = DataVersionStore(root).manifest(version)
    output.mkdir(parents=True, exist_ok=False)
    frames, bindings = {}, []
    expected = pd.date_range('2026-10-01', '2026-11-01', freq='h', inclusive='left', tz='UTC')
    for symbol in ('BTCUSDT', 'ETHUSDT'):
        key = f'{symbol}/bars_1h/2026-10'
        part = manifest['partitions'][key]
        frame = read_partition(root, part).sort_values('open_time').reset_index(drop=True)
        times = pd.DatetimeIndex(pd.to_datetime(frame['open_time'], utc=True))
        if not times.equals(expected):
            raise ValueError(f'{symbol}: requested hourly grid differs from observations')
        close = frame['close'].to_numpy(dtype=float)
        if not np.isfinite(close).all() or not (close > 0).all():
            raise ValueError(f'{symbol}: invalid close observations')
        frames[symbol] = close[1:] / close[:-1] - 1
        bindings.append({'symbol': symbol, 'partition': key, 'sha256': part['sha256'],
                         'rows': len(frame), 'first': str(times[0]), 'last': str(times[-1]),
                         'consumed_fields': ['open_time', 'close'],
                         'observed_columns': list(frame.columns)})
    qualification = 'CONDITIONAL_HISTORICAL_PRICE_RETURN_SCENARIO_MODELED_AVAILABILITY_NO_FUNDING_NO_EXECUTION'
    protocol = {'methods': ['equal', 'minimum_variance', 'risk_parity', 'hrp', 'cvar'],
                'lookback': 168, 'rebalance_every': 24, 'initial_capital': 10000,
                'investment': 0.95, 'max_weight': 0.95, 'transfer_cost_bps': 5,
                'periods_per_year': 8760, 'bootstrap_paths': 199,
                'mean_block_length': 24, 'seed': 2301, 'cvar_beta': 0.95}
    definition = {'schema_version': 1, 'qualification': qualification,
                  'timestamp_semantics': 'INTERVAL_START', 'protocol': protocol}
    labels = {s: f'{s}-price-return@{version}' for s in frames}
    data = {'schema_version': 1,
            'strategies': [{'strategy_id': s + '-price-return', 'version': version,
                            'account_id': s + '-MODELED-SLEEVE', 'currency': 'USDT',
                            'calendar': 'UTC_CONTINUOUS', 'return_period': '1h',
                            'evidence_status': qualification} for s in frames],
            'observations': [{'timestamp': at.isoformat(),
                              'available_at': (at + pd.Timedelta(hours=1)).isoformat(),
                              **{labels[s]: float(values[i]) for s, values in frames.items()}}
                             for i, at in enumerate(expected[1:])]}
    task = {'id': 'btc-eth-october-risk', 'entry': 'cross_strategy', 'parameters': {},
            'inputs': {'definition': 'definition.json', 'data': 'data.json'},
            'device': 'cpu', 'memory_budget_mb': 1024, 'gpu_memory_limit_mb': None,
            'timeout_seconds': 300, 'outputs': ['definition.json', 'study.json']}
    for name, value in [('definition.json', definition), ('data.json', data),
                        ('manifest.json', {'schema_version': 1, 'commit': commit,
                                           'timeout_seconds': 600, 'budget_cu': 0, 'tasks': [task]})]:
        (output / name).write_text(json.dumps(value, indent=2, allow_nan=False), encoding='utf-8')
    receipt = {'prepared_at': datetime.now(timezone.utc).isoformat(),
               'elapsed_seconds': perf_counter() - started, 'version': version,
               'source_identity': manifest['source_identity'], 'bindings': bindings,
               'inputs': {name: file_hash(output / name) for name in ('definition.json', 'data.json')},
               'observations': len(data['observations']), 'qualification': qualification,
               'availability': 'MODELED_BAR_CLOSE_NOT_HISTORICAL_ACQUISITION',
               'estimand': 'CONDITIONAL_ALLOCATION_OF_UNLEVERED_PRICE_RETURN_SLEEVES',
               'cost_scope': '5BP_L1_CAPITAL_TRANSFER_ONLY;NO_UNDERLYING_FEES_FUNDING_OR_MARGIN',
               'rights': 'EXISTING_PUBLIC_RESEARCH_ASSET;RAW_OBSERVATIONS_NOT_REDISTRIBUTED'}
    (output / 'preparation.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--market-root', type=Path, required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    prepare(args.market_root, args.version, args.output, args.commit)
