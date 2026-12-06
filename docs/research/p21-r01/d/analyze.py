"""Reproduce the bounded descriptive P21-R01-D analysis."""
import argparse
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

parser = argparse.ArgumentParser()
parser.add_argument('--evidence', type=Path, required=True)
parser.add_argument('--retained', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
inputs = [args.evidence/'historical-summary.json', args.evidence/'warning.json',
          args.retained/'warning-contrasts.csv', Path(__file__).with_name('protocol.json')]
history = json.loads(inputs[0].read_text(encoding='utf-8'))['summaries']
tests = json.loads(inputs[1].read_text(encoding='utf-8'))['inference']
with inputs[2].open(encoding='utf-8', newline='') as stream:
    contrasts = list(csv.DictReader(stream))
baselines = []
for baseline in ('no_warning', 'recent_mature_rank_ic', 'fixed_calendar_maintenance'):
    rows = [r for r in tests if r['baseline'] == baseline]
    pairs = [r for r in contrasts if r['baseline'] == baseline]
    baselines.append(dict(baseline=baseline, hypotheses=len(rows),
        computable=sum(r['status']=='OK' for r in rows),
        positive_means=sum(r.get('mean') is not None and r['mean']>0 for r in rows),
        holm_passes=sum(r.get('holm_p_value') is not None and r['holm_p_value']<0.05 for r in rows),
        paired_rows=len(pairs),
        baseline_mse=mean((float(r['target'])-float(r['baseline_forecast']))**2 for r in pairs),
        augmented_mse=mean((float(r['target'])-float(r['augmented_forecast']))**2 for r in pairs)))
groups = defaultdict(list)
for row in history:
    groups[row['family'],row['model'],row['seed']].append(row)
stability = []
for (family, model, seed), rows in sorted(groups.items()):
    rows = sorted(rows,key=lambda r:r['year'])
    values = [r['rank_ic_mean'] for r in rows if r['status']=='OK' and r['rank_ic_mean'] is not None]
    stability.append(dict(family=family, model=model, seed=seed,
        annual=[{k:r.get(k) for k in ('year','status','rank_ic_mean','rank_ic_valid_days')} for r in rows],
        negative_years=sum(v<0 for v in values), annual_range=max(values)-min(values) if values else None))
fusions = []
for row in history:
    if row['model'].startswith('fusion_'):
        members = [r for r in history if r['family']==row['family'] and r['year']==row['year'] and
                   r['seed']==20261203 and r['model'] in ('ridge','lightgbm','xgboost','mlp','gru')]
        member_mean=mean(r['rank_ic_mean'] for r in members)
        fusions.append(dict(family=row['family'], year=row['year'], fusion=row['model'],
            rank_ic=row['rank_ic_mean'], member_mean_rank_ic=member_mean,
            descriptive_difference=row['rank_ic_mean']-member_mean))
result=dict(qualification='HISTORICAL_REUSE_PSEUDO_OOS', candidate_count=len(history),
    contrast_count=len(contrasts), baseline_diagnostics=baselines, stability=stability,
    fixed_fusion_comparisons=fusions, insufficient_tests=[r for r in tests if r['status']!='OK'],
    economic_status='DATA_LIMITED', market_risk_status='NOT_COMPUTABLE',
    prospective_observation_days_added=0,
    inputs=[dict(path=str(p.resolve()),sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in inputs])
args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
print(json.dumps(dict(baselines=baselines, fusion_positive=sum(r['descriptive_difference']>0 for r in fusions), fusion_count=len(fusions)),ensure_ascii=False))
