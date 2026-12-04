"""Reuse frozen Grid validation accounts and prepare fixed-schedule cost stress."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

import pandas as pd

from factorlab.experiments.regime_optimization_study import identity
from factorlab.research.parameter_surface import Candidate, SurfaceContext, account_row, surface_json


def write(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def prepare(study, prepared, robustness_protocol, output, commit):
    study, prepared, output = map(Path, (study, prepared, output))
    spec = json.loads((study / 'protocol.json').read_text())
    policies = json.loads(Path(robustness_protocol).read_text())
    output.mkdir(parents=True, exist_ok=False)
    bars = pd.read_parquet(prepared / 'collector' / spec['grid_symbol'] / 'bars_1h.parquet')
    bars.index = pd.DatetimeIndex(pd.to_datetime(bars.open_time, utc=True))
    fold = spec['folds'][0]
    context = SurfaceContext(spec['data_version'], 'f1/validation', 'VALIDATION',
        *fold['validation'], 'ALL', '1000 USDT; 4bps fee; 6bps slippage; unfunded; no terminal liquidation',
        'same_asset_daily_close', qualification=spec['qualification'])
    close = bars.close.astype(float).resample('D').last()
    benchmark = close.pct_change().loc[context.start:pd.Timestamp(context.end)-pd.Timedelta(days=1)]
    rows = []
    for factor in spec['grid_entry_factors']:
        from factorlab.research.regime_optimization import ParameterMapping
        key = identity(ParameterMapping((str(factor),)*3, str(factor)))
        source = study / 'grid/f1/replays' / key
        daily = pd.read_csv(source / 'daily.csv', index_col=0, parse_dates=True)
        daily.index = pd.to_datetime(daily.index, utc=True)
        fills = pd.read_csv(source / 'fills.csv')
        metrics = json.loads((source / 'metrics.json').read_text())
        rows.append(account_row(Candidate('traded-grid', str(factor), {'entry_factor': factor}),
            context, daily, fills, capital=1000, source_receipt=spec['study_id'] + '/validation/' + key,
            benchmark=benchmark, fees=metrics['fees'], transaction_cost=metrics['transaction_cost']))
    (output / 'surface.json').write_text(surface_json(rows) + '\n', encoding='utf-8')
    definition = dict(surface_input='data', context=asdict(context),
        candidates=[r.to_dict()['candidate'] for r in rows], axes=policies['axes']['grid'],
        stability=policies['stability'], objectives=policies['objectives'],
        search_id=spec['study_id'] + '/reused-validation/objectives',
        scope='post-disclosure diagnostic; existing P19-08 rules; no Test reselection or new accounts')
    write(output / 'robustness.json', definition)
    start, end = map(pd.Timestamp, fold['test'])
    native = []
    for timestamp, row in bars.loc[(bars.index >= start) & (bars.index < end)].iterrows():
        native.append(dict(id=str(timestamp.value), time=timestamp.isoformat(), price=float(row.close),
            close=float(row.close), high=float(row.high), low=float(row.low), volume=int(float(row.volume)),
            completed_bar=True))
    pd.DataFrame(native).to_parquet(output / 'bars.parquet', index=False)
    write(output / 'rules.json', spec['grid']['rules'])
    write(output / 'seed.json', bars.loc[bars.index < start, 'close'].astype(float).iloc[-25:].tolist())
    strategies = {}
    inputs = dict(definition='stress.json', bars='bars.parquet', rules='rules.json', seed='seed.json')
    for arm in ('A', 'D'):
        schedule = pd.read_csv(study / 'grid' / (arm + '-schedule.csv'), index_col=0, parse_dates=True)
        schedule.index = pd.to_datetime(schedule.index, utc=True)
        lagged = schedule.shift(1).loc[(schedule.index >= start) & (schedule.index < end)]
        budget = pd.DataFrame(dict(target_weight=lagged.risk, entry_factor=lagged.candidate.astype(float),
            pause_buys=False, state=lagged.candidate.astype(str) + '/' + lagged.risk.astype(str)), index=lagged.index)
        filename = arm + '-budget.parquet'
        budget.to_parquet(output / filename)
        inputs['schedule_' + arm] = filename
        strategies[arm] = dict(type='grid', bars='bars', rules='rules', config=spec['grid']['config'],
            budget_schedule='schedule_' + arm, seed_prices='seed', estimand='fixed_schedule_execution',
            annualization=365, execution=dict(capital=1000, fee_rate=.0004, slippage=.0006,
                participation=.01, instrument_id=spec['grid_symbol'], interval='1h', market='BINANCE_USDM'))
    stress = dict(schema_version=1, qualification=spec['qualification'], strategies=strategies,
        study=dict(seed=19101, workers=2, memory_mb=1536, worker_memory_mb=512, parent_memory_mb=256,
            repetitions=2000, path_ids=[0], mean_block_length=5.,
            scenarios=[dict(name='baseline', seed=19101, components=[]),
                dict(name='frozen_double_cost', seed=19101, components=[
                    dict(kind='fees', value=2., unit='multiplier'),
                    dict(kind='slippage', value=2., unit='multiplier')])]))
    write(output / 'stress.json', stress)
    tasks = []
    for name, entry, named, outputs in (
        ('grid-robustness', 'parameter_robustness', dict(definition='robustness.json', data='surface.json'),
         ['report.json', 'stability.json', 'selections.json', 'search.json']),
        ('grid-cost-stress', 'strategy_stress', inputs, ['report.json', 'study/result.json'])):
        tasks.append(dict(id=name, entry=entry, parameters={}, inputs=named, device='cpu',
            memory_budget_mb=2048, gpu_memory_limit_mb=None, timeout_seconds=600, outputs=outputs))
    write(output / 'manifest.json', dict(schema_version=1, commit=commit, timeout_seconds=1300,
        budget_cu=0, tasks=tasks))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('study', 'prepared', 'robustness-protocol', 'output', 'commit'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    prepare(args.study, args.prepared, args.robustness_protocol, args.output, args.commit)
