"""Prepare bounded installed-worker engineering cases and a version-1 manifest."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import numpy as np
import pandas as pd


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')


def prepare(source, output, commit):
    from factorlab.research.financial_econometrics import EconometricDesign
    output.mkdir(parents=True, exist_ok=False)
    prepared = json.loads((source / 'definitions.json').read_text(encoding='utf-8'))
    tasks = []
    for item in prepared['tasks']:
        for relative in item['inputs'].values():
            destination = output / relative
            if not destination.exists():
                shutil.copyfile(source / relative, destination)
        tasks.append(dict(id=item['id'].replace('_', '-'), entry='financial_econometrics',
            parameters={}, inputs=item['inputs'], device='cpu', memory_budget_mb=1024,
            gpu_memory_limit_mb=None, timeout_seconds=300, outputs=['definition.json', 'study.json']))
    rng = np.random.default_rng(2203)
    calendar = pd.date_range('2020-01-01', periods=120, tz='UTC')
    rows = []
    for t, date in enumerate(calendar):
        for entity in range(40):
            if (t + entity) % 13 == 0:
                continue
            x, control = rng.normal(size=2)
            rows.append(dict(entity=str(entity), time=date, x=x, control=control,
                y=.003*x-.002*control+entity*.0001+np.sin(t)*.001+rng.normal(scale=.001)))
    frame = pd.DataFrame(rows)
    frame.to_parquet(output / 'controlled-panel.parquet', index=False)
    design = EconometricDesign(y='y', x=('x', 'control'), calendar=tuple(x.isoformat() for x in calendar),
        identity={'source':'controlled_dgp_seed_2203'}, units={'y':'fraction','x':'unit','control':'unit'}, currency='USD',
        point_in_time='controlled_not_empirical')
    for method, options in [('fama_macbeth', {'options':dict(hac_lags=5, bootstrap_block_days=5,
            bootstrap_repetitions=199, min_valid_days=30, holding_days=1)}),
            ('panel',dict(effects='twoway',cluster='twoway',min_clusters=30))]:
        name = 'engineering-' + method.replace('_','-')
        definition = dict(schema_version=1,method=method,qualification='CONTROLLED_ENGINEERING_NOT_REAL_R2',
            hypotheses=[name],family=[name],options=options,design=asdict(design))
        save(output / (name+'.json'), definition)
        tasks.append(dict(id=name,entry='financial_econometrics',parameters={},
            inputs={'definition':name+'.json','data':'controlled-panel.parquet'},device='cpu',
            memory_budget_mb=1024,gpu_memory_limit_mb=None,timeout_seconds=300,outputs=['definition.json','study.json']))
    manifest = dict(schema_version=1,commit=commit,timeout_seconds=14400,budget_cu=0,tasks=tasks)
    save(output/'manifest.json',manifest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--commit',required=True)
    args=parser.parse_args()
    prepare(args.source,args.output,args.commit)


if __name__=='__main__':
    main()
