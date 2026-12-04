"""Prepare a deterministic synthetic complete-study manifest; not financial evidence."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.research.data_versions import DataVersionStore


def prepare(output, commit, specification):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    raw = output / 'raw'
    symbol = raw / 'BTCUSDT'
    symbol.mkdir(parents=True)
    index = pd.date_range('2025-01-01', periods=40 * 24, freq='h', tz='UTC')
    x = np.arange(len(index))
    price = 100 + 8 * np.sin(2 * np.pi * x / 96)
    bars = pd.DataFrame(dict(open_time=index, open=price, high=price+1, low=price-1,
        close=price, volume=10000., quote_volume=price*10000,
        taker_buy_volume=5000., taker_buy_quote_volume=price*5000))
    bars.to_parquet(symbol / 'bars_1h.parquet', index=False)
    pd.DataFrame(dict(funding_time=index[::8], funding_rate=.0001,
                      mark_price=price[::8])).to_parquet(symbol / 'funding.parquet', index=False)
    rules = dict(onboardDate=0, filters=[
        dict(filterType='LOT_SIZE', stepSize='0.01', minQty='0.01'),
        dict(filterType='PRICE_FILTER', tickSize='0.01'),
        dict(filterType='MIN_NOTIONAL', notional='1')])
    (symbol / 'current_rules.json').write_text(json.dumps(rules), encoding='utf-8')
    (raw / 'qualification_manifest.json').write_text(json.dumps(
        dict(symbols={'BTCUSDT': dict(errors=[])})), encoding='utf-8')
    store = DataVersionStore(output / 'data')
    version = store.update(raw)
    spec = json.loads(Path(specification).read_text(encoding='utf-8'))
    spec.update(study_id='p19-r01-regime-entry-smoke', qualification='CONDITIONAL_SYNTHETIC',
        data_version=version['version_id'], symbols=['BTCUSDT'],
        grid_entry_factors=[.75, 1.], high_volatility_risk_multipliers=[.5, 1.],
        minimum_state_observations=4)
    spec['folds'] = [dict(id='smoke', train=['2025-01-01T00:00:00Z', '2025-01-25T00:00:00Z'],
        validation=['2025-01-25T00:00:00Z', '2025-02-02T00:00:00Z'],
        test=['2025-02-02T00:00:00Z', '2025-02-10T00:00:00Z'])]
    spec['inference'].update(hac_lags=1, bootstrap_block_days=2,
        bootstrap_repetitions=100, min_valid_days=5)
    spec['stationary_mean_block_length'] = 2.
    spec['overfitting']['partitions'] = 4
    spec['execution'].update(capital=1000., participation=1., rebalance_hours=24)
    spec['grid'].update(order_capital_fraction=.1, inventory_capital_fraction=.8,
                        max_turnover=1000., max_drawdown=.9)
    definition = output / 'definition.json'
    definition.write_text(json.dumps(spec, indent=2)+'\n', encoding='utf-8')
    inputs = dict(definition='definition.json', data='data/versions/'+version['version_id']+'.json')
    for n, partition in enumerate(version['partitions'].values()):
        inputs['data_'+str(n)] = 'data/'+partition['path']
    task = dict(id='regime-smoke', entry='regime_optimization', parameters={}, inputs=inputs,
        device='cpu', memory_budget_mb=2048, gpu_memory_limit_mb=None, timeout_seconds=600,
        outputs=['report.json', 'study/selection-lock.json', 'study/inference.json',
                 'study/grid/test/A/fills.csv', 'study/signal/test/A/fills.csv'])
    manifest = dict(schema_version=1, commit=commit, timeout_seconds=660, budget_cu=0., tasks=[task])
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8')
    return output / 'manifest.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--specification', required=True, type=Path)
    args = parser.parse_args()
    print(prepare(args.output, args.commit, args.specification))


if __name__ == '__main__':
    main()
