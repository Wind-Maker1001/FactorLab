"""Prepare a bounded synthetic public Research Runner manifest."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


def prepare(output, commit):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    dates = pd.date_range('2020-01-01', periods=90, tz='UTC')
    rng = np.random.default_rng(2102)
    values = rng.normal(.0003, .01, (90, 3))
    values[:, 1] = .4*values[:, 0]+.7*values[:, 1]
    strategies = [dict(strategy_id=name, version='1', account_id=name, currency='USD',
                       calendar='DAILY_UTC', return_period='daily', evidence_status='CONDITIONAL_SYNTHETIC')
                  for name in ('a', 'b', 'c')]
    rows = [dict(timestamp=str(at), available_at=str(at+pd.Timedelta(hours=23)),
                 **{name+'@1': float(values[i, j]) for j, name in enumerate(('a', 'b', 'c'))})
            for i, at in enumerate(dates)]
    definition = dict(schema_version=1, qualification='CONDITIONAL_SYNTHETIC', timestamp_semantics='INTERVAL_START',
                      protocol=dict(lookback=20, rebalance_every=10, bootstrap_paths=99))
    data = dict(schema_version=1, strategies=strategies, observations=rows)
    task = dict(id='cross-strategy', entry='cross_strategy', parameters={},
                inputs=dict(definition='definition.json', data='data.json'), device='cpu',
                memory_budget_mb=1024, gpu_memory_limit_mb=None, timeout_seconds=300,
                outputs=['definition.json', 'study.json'])
    manifest = dict(schema_version=1, commit=commit, timeout_seconds=600, budget_cu=0, tasks=[task])
    for name, item in [('definition', definition), ('data', data), ('manifest', manifest)]:
        (output/(name+'.json')).write_text(json.dumps(item, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    prepare(args.output, args.commit)
