"""Rebuild compact evidence from existing model outputs, without training."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .diagnostics import compare_predictions, daily_prediction_metrics, ordered_scores


def summarize_suite(output, *, evidence):
    root, destination = Path(output), Path(evidence)
    suite = json.loads((root / 'suite.json').read_text(encoding='utf-8'))
    destination.mkdir(parents=True, exist_ok=True)
    daily_parts, predictions, ledger = [], {}, []
    for job in suite['jobs']:
        row = dict(job)
        if job['status'] == 'COMPLETED':
            path = Path(job['output'])
            result = json.loads((path / 'result.json').read_text(encoding='utf-8'))
            frame = pd.read_csv(path / 'predictions.csv', dtype={'symbol': str, 'date': str})
            test = frame.loc[frame.role.eq('test')].copy()
            metrics = daily_prediction_metrics(test, minimum_cross_section=12)
            metrics['job'] = job['job']
            daily_parts.append(metrics)
            predictions[job['job']] = test
            ordered = ordered_scores(test, tie_seed=2001)
            shuffled = ordered_scores(test.sample(frac=1, random_state=2001), tie_seed=2001)
            if ordered[['date', 'symbol']].to_records(index=False).tolist() != shuffled[['date', 'symbol']].to_records(index=False).tolist():
                raise ValueError('Input-order invariance failed')
            rows = [ordered_scores(test, tie_seed=seed).groupby('date').head(5)
                    for seed in (2001, 2002, 2003)]
            membership = [part.groupby('date').symbol.agg(lambda values: tuple(sorted(values))) for part in rows]
            sensitivities = [int((membership[0] != member).sum()) for member in membership[1:]]
            row.update(result=result, test_rows=len(test), dates=len(metrics),
                       mean_ic=_number(metrics.ic.mean()), mean_rank_ic=_number(metrics.rank_ic.mean()),
                       undefined_ic_dates=int(metrics.ic.isna().sum()),
                       mean_coverage=float(metrics.coverage.mean()),
                       mean_tie_fraction=float(metrics.tie_fraction.mean()),
                       minimum_prediction_variance=_number(metrics.prediction_variance.min()),
                       input_order_invariant=True, top5_tie_membership_changed_dates=sensitivities)
        ledger.append(row)
    comparisons = []
    for name, left in predictions.items():
        if '-fl-' not in name:
            continue
        other = name.replace('-fl-', '-qlib-')
        if other in predictions:
            comparisons.append(dict(left=name, right=other, **compare_predictions(left, predictions[other])))
    correlation_rows = []
    for year in (2023, 2024, 2025):
        arms = {name: frame.set_index(['date', 'symbol']).score
                for name, frame in predictions.items()
                if name.startswith(str(year)) and '-fl-' in name and name.endswith('20261203')}
        wide = pd.DataFrame(arms)
        for a in wide:
            for b in wide:
                if a < b:
                    corr = wide[a].corr(wide[b]) if wide[a].nunique() > 1 and wide[b].nunique() > 1 else np.nan
                    correlation_rows.append(dict(year=year, left=a, right=b, pearson=_number(corr)))
    result = dict(schema_version=1, qualification='HISTORICAL_REUSE_PSEUDO_OOS',
                  prospective_observations_added=0, ledger=ledger,
                  framework_comparisons=comparisons, model_correlations=correlation_rows,
                  financial_status='NOT_ADMITTED_PRICE_ACTION_COST_CAPACITY_PENDING',
                  financial_metrics=None,
                  inference_status='NOT_RUN_NO_ADMITTED_ACCOUNT_RETURNS')
    (destination / 'implementation-evidence.json').write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf-8')
    if daily_parts:
        pd.concat(daily_parts, ignore_index=True).to_csv(destination / 'daily-prediction-metrics.csv', index=False)
    return result


def _number(value):
    return float(value) if pd.notna(value) and np.isfinite(value) else None
