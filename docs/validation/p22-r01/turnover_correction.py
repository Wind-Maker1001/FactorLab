"""Derive turnover-only corrections from retained evaluations; never replay strategies.

Daily gross traded notional / (previous normalized NAV * initial cash), using
NAV one before the first session; window turnover is the sum, without halving.
Saved evaluation tables have ten-decimal serialization precision; results here
use those retained values rather than claiming full execution precision.
"""
import argparse
import json
from pathlib import Path

import pandas as pd


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    financial = load(args.local / 'p22-02-sequential-v5/financial-results.json')
    surface = load(args.local / 'p22-02-surface-v1/surface.json')
    results = []
    corrected = {}
    for run, ledger in [('p22-02-sequential-v5', financial),
                        ('p22-02-parallel-v1', load(args.local / 'p22-02-parallel-v1/study-results.json'))]:
        for candidate in ledger['candidates']:
            if candidate['status'] != 'COMPLETED':
                continue
            name = candidate['candidate_id']
            directory = (args.local / 'p22-02-variant03-recovered' / name
                         if run == 'p22-02-sequential-v5' and name == 'variant_03'
                         else args.local / run / name / 'local' / name)
            source = directory / 'evaluation.json'
            evaluation = load(source)
            daily = pd.DataFrame(evaluation['tables']['daily']['data'])
            trades = pd.DataFrame(evaluation['tables']['trades']['data'])
            cash = load(directory / 'definition.json')['account']['initial_cash']
            gross = trades.groupby('execution_date').trade_notional.sum()
            turnover = daily.date.map(gross).fillna(0.) / (daily.strategy_nav.shift(1, fill_value=1.) * cash)
            value = float(turnover.sum())
            patch = {'source_evaluation': str(source), 'initial_cash': cash,
                     'daily_turnover': [{'date': date, 'turnover': amount}
                                        for date, amount in zip(daily.date, turnover)],
                     'portfolio_turnover': value}
            save(args.output / (run + '-' + name + '.json'), patch)
            results.append({'run': run, 'candidate_id': name,
                            'before': evaluation['metrics']['portfolio_turnover']['value'],
                            'after': value, 'source_evaluation': str(source)})
            if run == 'p22-02-sequential-v5':
                corrected[name] = value
    for row in surface['rows']:
        name = row['candidate']['candidate_id']
        if name in corrected:
            row['metrics']['turnover']['value'] = corrected[name]
    surface['metric_definitions']['turnover'] = ['gross traded notional/opening equity/window', -1]
    save(args.output / 'surface.json', surface)
    evidence = {'definition': 'sum(daily gross traded notional / (prior strategy_nav * initial_cash)); first prior NAV=1; no halving',
                'precision': 'Recomputed from retained ten-decimal evaluation tables',
                'affected_fields': ['evaluation.tables.daily.data[*].turnover',
                                    'evaluation.metrics.portfolio_turnover.value',
                                    'replay report/summary.metrics.portfolio_turnover.value',
                                    'surface.rows[*].metrics.turnover.value',
                                    'surface.metric_definitions.turnover'],
                'candidate_count': len(corrected), 'results': results,
                'variant_03': 'Existing successful recovered bundle; outer dispatch failure retained in original financial-results.json',
                'objective_admission': load(args.local / 'p22-02-surface-v1/objective-admission.json'),
                'derived_output': str(args.output)}
    save(args.evidence, evidence)
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
