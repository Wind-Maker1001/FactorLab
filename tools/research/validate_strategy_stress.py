"""Reproduce the frozen P19-09 historical account stress campaign."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))

from factorlab.experiments.strategy_stress import StressStudy, run_stress_study, write_json
from factorlab.experiments.strategy_workloads import load_strategy_inputs
from factorlab.research.strategy_stress import Scenario
from factorlab.research.strategy_stress.adapters import IndependentReplayAdapter, GridReplayAdapter, FundingCarryReplayAdapter
from factorlab.research.strategy_stress.frozen import FrozenFundingIntent


def build_signal(inputs):
    definition, market = load_strategy_inputs(inputs/'definition.json', inputs/'market.npz')
    window = definition['window']
    return IndependentReplayAdapter(market, 'v179', package_dir=inputs,
        start=window['start'], end=window['end'], window_name=window['name'],
        execution=definition['execution'], provider_options=dict(omit_sndk=window['default_omit_sndk']))


def build_grid(path):
    from factorlab.experiments.grid_funding_adaptive import make_grid_config
    from factorlab.strategies.grid_execution import GridRules
    from factorlab.trading.contracts import Market
    frozen = json.loads((ROOT/'configs/research/p8_r10_strategy_a_fixed.json').read_text())
    frame = pd.read_parquet(path)
    time_column = next(c for c in ('timestamp', 'open_time', 'date', 'time') if c in frame)
    times = pd.to_datetime(frame[time_column], utc=True)
    bars = [dict(id=f'history-{i}', time=t.isoformat(), price=float(row.close),
                 close=float(row.close), open=float(row.open), high=float(row.high),
                 low=float(row.low), volume=int(Decimal(str(row.volume))), completed_bar=True)
            for i, (t, row) in enumerate(zip(times, frame.itertuples()))]
    base = frozen['base_parameters']
    config = make_grid_config(bars[0]['close'], half_width_pct=base['half_width_pct'],
        max_cash_committed=10., fee_bps=base['fee_bps'], slippage_bps=base['slippage_bps'],
        order_ttl=base['order_ttl'], breakout=base['breakout'])
    rules = GridRules(**{k: Decimal(v) for k, v in frozen['rules'].items()})
    return GridReplayAdapter(bars, config, rules, execution=dict(capital=Decimal('10'),
        fee_rate=Decimal('0.0003'), slippage=Decimal('0.0002'), participation=Decimal('.01'),
        interval='1h', market=Market.BINANCE_USDM, instrument_id='BINANCE:USDM:NVDAUSDT'))


def build_funding(data, terminal):
    from factorlab.dataset.identity import file_hash
    from factorlab.research.cross_sectional_data import load_public_panel
    from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
    contract = json.loads((ROOT/'results/p14-04-alpha-discovery/accounts/base/frozen-contract.json').read_text())
    # These are frozen financial input identities, not post-edit file checks.
    for key, expected in contract['input_identity'].items():
        if file_hash(data/key) != expected:
            raise ValueError('frozen historical input mismatch: '+key)
    for key, expected in contract['terminal_funding_identity'].items():
        if file_hash(terminal/key) != expected:
            raise ValueError('frozen terminal funding input mismatch: '+key)
    panel = load_public_panel(data)
    config = contract['config']
    cutoff = pd.Timestamp(config['data']['end'])
    for symbol, events in panel.funding.items():
        tail = pd.read_parquet(terminal/symbol/'funding.parquet').rename(columns={
            'funding_time':'timestamp', 'funding_rate':'rate', 'mark_price':'mark'})
        tail['timestamp'] = pd.to_datetime(tail.timestamp, utc=True)
        tail[['rate', 'mark']] = tail[['rate', 'mark']].astype(float)
        panel.funding[symbol] = pd.concat([events.loc[events.timestamp < cutoff],
            tail.loc[tail.timestamp >= cutoff]], ignore_index=True)
    start, end = config['windows']['test']
    bars, funding, rules, qualification = prepare_execution_panel(panel, start, end)
    symbols = [r['symbol'] for r in qualification if r['status']=='CONDITIONAL_EXECUTABLE']
    factory = FrozenFundingIntent(panel, config)
    portfolio, execution = config['portfolio'], config['execution']
    return FundingCarryReplayAdapter({s:bars[s] for s in symbols}, None,
        {s:funding[s] for s in symbols}, {s:rules[s] for s in symbols},
        start=pd.Timestamp(start), end=pd.Timestamp(end)-pd.Timedelta(hours=1),
        intent_factory=factory, execution=dict(capital=portfolio['capital_usdt'],
            fee_rate=execution['fee_rate'], slippage_bps=execution['slippage_bps'],
            participation=execution['participation'], allow_short=True, allow_missing=True,
            reserve_policy=dict(trigger=portfolio['reserve_trigger'], restore=portfolio['reserve_restore'])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--signal-inputs', type=Path, required=True)
    parser.add_argument('--grid-bars', type=Path, required=True)
    parser.add_argument('--funding-data', type=Path, required=True)
    parser.add_argument('--terminal-funding', type=Path, required=True)
    parser.add_argument('--strategies', nargs='+', default=['signal','grid','funding'])
    parser.add_argument('--scenarios', nargs='+')
    parser.add_argument('--workers', type=int)
    args = parser.parse_args()
    definition = json.loads((ROOT/'configs/research/p19_09_strategy_stress.json').read_text())
    scenarios = tuple(Scenario.from_dict(dict(version=1, seed=definition['seed'], **s))
                      for s in definition['scenarios'] if args.scenarios is None or s['name'] in args.scenarios)
    adapters = {}
    if 'signal' in args.strategies:
        adapters['signal_v179'] = build_signal(args.signal_inputs)
    if 'grid' in args.strategies:
        adapters['grid_fixed'] = build_grid(args.grid_bars)
    if 'funding' in args.strategies:
        adapters['funding_carry_168'] = build_funding(args.funding_data, args.terminal_funding)
    study = StressStudy(scenarios, seed=definition['seed'], workers=args.workers or definition['workers'],
        memory_mb=definition['memory_mb'], worker_memory_mb=definition['worker_memory_mb'],
        parent_memory_mb=definition['parent_memory_mb'], repetitions=definition['repetitions'],
        mean_block_length=definition['mean_block_length'])
    annualization = {name:252 if name=='signal_v179' else 365 for name in adapters}
    from factorlab.dataset.identity import file_hash
    identities = {}
    if 'signal' in args.strategies:
        identities['signal'] = {name:file_hash(args.signal_inputs/name) for name in ('definition.json', 'market.npz')}
    if 'grid' in args.strategies:
        identities['grid'] = dict(bars=file_hash(args.grid_bars),
            config=file_hash(ROOT/'configs/research/p8_r10_strategy_a_fixed.json'))
    if 'funding' in args.strategies:
        identities['funding'] = dict(contract=file_hash(ROOT/'results/p14-04-alpha-discovery/accounts/base/frozen-contract.json'))
    result = run_stress_study(adapters, study, args.output, annualization=annualization,
        input_identity=identities)
    print(json.dumps(dict(runs=len(result['runs']),
        statuses={s:sum(r['status']==s for r in result['runs']) for s in ('COMPLETED','UNSUPPORTED','FAILED','ACCOUNT_EXIT')},
        resources=result['resources'])), flush=True)


if __name__ == '__main__':
    main()
