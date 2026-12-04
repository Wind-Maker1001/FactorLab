"""Prepare bounded synthetic inputs for the public robustness and native stress entries."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.research.parameter_surface import Candidate, SurfaceContext, account_row, surface_json


def prepare(output, commit):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    dates = pd.date_range('2024-01-01', periods=80, tz='UTC')
    prices = 100 * np.exp(np.cumsum(np.sin(np.arange(80)) * .004))
    bars = pd.DataFrame(dict(open=prices, high=prices*1.01, low=prices*.99,
                            close=prices, volume=10000.), index=dates)
    bars.to_parquet(output/'bars.parquet')
    pd.DataFrame({'A': .5}, index=dates[::5]).to_parquet(output/'weights.parquet')
    rules = {'A': dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01')}
    (output/'rules.json').write_text(json.dumps(rules), encoding='utf-8')
    context = SurfaceContext('synthetic-entry-smoke', 'validation', 'VALIDATION',
        dates[0].isoformat(), (dates[-1]+pd.Timedelta(days=1)).isoformat(), 'ALL',
        'synthetic net returns; fixed booked costs', 'synthetic benchmark',
        qualification='CONDITIONAL_SYNTHETIC')
    rows, declarations = [], []
    for i, factor in enumerate((.5, .75, 1.)):
        candidate = Candidate('synthetic', f'candidate_{i}', {'entry_factor':factor})
        returns = .001 + .002*np.sin(np.arange(80)) - i*.00005
        daily = pd.DataFrame({'return':returns, 'equity':1000*np.cumprod(1+returns)}, index=dates)
        fills = pd.DataFrame({'notional':[100., -100.]})
        rows.append(account_row(candidate, context, daily, fills, capital=1000,
            source_receipt=f'conditional-synthetic-account-{i}', fees=1., transaction_cost=2.))
        declarations.append(dict(strategy_id=candidate.strategy_id, candidate_id=candidate.candidate_id,
                                 coordinates=dict(candidate.coordinates), purpose=candidate.purpose))
    (output/'surface.json').write_text(surface_json(rows)+'\n', encoding='utf-8')
    terms = [dict(metric='net_return', direction=1, unit='fraction/window'),
             dict(metric='max_drawdown', direction=-1, unit='positive loss fraction')]
    definition = dict(surface_input='data', context=asdict(context), candidates=declarations,
        axes=[dict(name='entry_factor', levels=[.5,.75,1.])],
        stability=dict(metric='net_return', direction=1, minimum_utility=0.,
                       max_sensitivity=.1, max_decay=.1, max_category_contrast=.1),
        objectives=[dict(objective_id='composite', terms=terms, mode='SCALAR'),
                    dict(objective_id='pareto', terms=terms, mode='PARETO')],
        search_id='p19-r01/synthetic-robustness', scope='declared synthetic candidates x frozen policies')
    (output/'robustness.json').write_text(json.dumps(definition, indent=2)+'\n', encoding='utf-8')
    stress = dict(schema_version=1, qualification='CONDITIONAL_SYNTHETIC',
        study=dict(seed=19, workers=1, memory_mb=1024, worker_memory_mb=512,
            parent_memory_mb=256, repetitions=100, path_ids=[0], mean_block_length=5.,
            scenarios=[dict(name='baseline',seed=19,components=[]),
                       dict(name='fees',seed=19,components=[dict(kind='fees',value=2.,unit='multiplier')])]),
        strategies=dict(native=dict(type='funding_carry',estimand='fixed_intent',
            bars={'A':'bars_a'}, weights='weights', funding={}, rules='rules',
            start=dates[0].isoformat(), end=dates[-1].isoformat(), annualization=365,
            execution=dict(capital=1000.))))
    (output/'stress.json').write_text(json.dumps(stress, indent=2)+'\n', encoding='utf-8')
    tasks = []
    for name, entry, inputs, outputs in (
            ('robustness-smoke','parameter_robustness',dict(definition='robustness.json',data='surface.json'),
             ['report.json','surface.json','stability.json','selections.json','search.json']),
            ('stress-smoke','strategy_stress',dict(definition='stress.json',bars_a='bars.parquet',
                weights='weights.parquet',rules='rules.json'), ['report.json','study/result.json','study/study.json'])):
        tasks.append(dict(id=name,entry=entry,parameters={},inputs=inputs,device='cpu',
            memory_budget_mb=2048,gpu_memory_limit_mb=None,timeout_seconds=180,outputs=outputs))
    manifest = dict(schema_version=1,commit=commit,timeout_seconds=400,budget_cu=0,tasks=tasks)
    path = output/'manifest.json'
    path.write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    return path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    print(prepare(args.output, args.commit))
