"""Summarize preserved standard-study predictions without fitting models."""
import argparse
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from factorlab.research.model_benchmark.diagnostics import daily_prediction_metrics


def summarize(suite_root, fusion_root, output):
    suite_root, fusion_root, output = map(Path, (suite_root, fusion_root, output))
    suite = json.loads((suite_root / 'suite.json').read_text())
    summaries, daily_frames = [], []
    for job in suite['jobs']:
        entry = dict(job=job['job'], status=job['status'])
        if job['status'] == 'COMPLETED':
            root = Path(job['output'])
            result = json.loads((root / 'result.json').read_text())
            frame = pd.read_csv(root / 'test_predictions.csv')
            metrics = daily_prediction_metrics(frame, minimum_cross_section=5)
            metrics['candidate'] = job['job']
            daily_frames.append(metrics)
            entry.update(family=result['family'], model=result['model'], seed=result['seed'], year=result['year'],
                         training=result['training_result'], metrics=metrics.select_dtypes('number').mean().to_dict())
        summaries.append(entry)
    for fusion in json.loads((fusion_root / 'fusions.json').read_text()):
        name = f"{fusion['family']}-{fusion['year']}-{fusion['method']}"
        frame = pd.read_csv(fusion_root / name / 'predictions.csv')
        labels = pd.read_csv(suite_root / f"{fusion['family']}-{fusion['year']}-ridge-20261203" / 'model/test_predictions.csv')
        frame['date'] = pd.to_datetime(frame.date)
        labels['date'] = pd.to_datetime(labels.date)
        frame = frame.merge(labels[['date', 'symbol', 'label', 'economic_label']], on=['date', 'symbol'], validate='one_to_one')
        metrics = daily_prediction_metrics(frame, minimum_cross_section=5)
        metrics['candidate'] = name
        daily_frames.append(metrics)
        summaries.append(dict(job=name, status='COMPLETED', family=fusion['family'], year=fusion['year'],
                              model=fusion['method'], metrics=metrics.select_dtypes('number').mean().to_dict(),
                              receipt_id=fusion['receipt_id']))
    output.mkdir(parents=True, exist_ok=True)
    pd.concat(daily_frames, ignore_index=True).to_csv(output / 'standard-daily-metrics.csv', index=False)
    payload = dict(qualification='HISTORICAL_REUSE_PSEUDO_OOS', forward_days_added=0,
                   financial_status='DATA_LIMITED', candidates=summaries)
    # Undefined daily diagnostics remain missing, never become zero.
    payload = json.loads(pd.Series([payload]).to_json(orient='values'))[0]
    (output / 'standard-results.json').write_text(json.dumps(payload, indent=2, allow_nan=False))
    print(json.dumps({'model_jobs': len(suite['jobs']), 'fusion_jobs': len(summaries)-len(suite['jobs'])}))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--suite', required=True)
    p.add_argument('--fusions', required=True)
    p.add_argument('--output', required=True)
    a = p.parse_args()
    summarize(a.suite, a.fusions, a.output)
