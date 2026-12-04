"""Publish fixed primary-seed fusions only after real model scores exist."""
import json
from pathlib import Path

import pandas as pd

from factorlab.models.ensemble import fuse_predictions
from factorlab.models.receipts import PredictionReceipt
from .standard import FAMILIES, PRIMARY_SEED, ensemble_definition


def publish_fusions(suite_root, output):
    root, output = Path(suite_root), Path(output)
    suite = json.loads((root / 'suite.json').read_text(encoding='utf-8'))
    jobs = {job['job']: job for job in suite['jobs']}
    output.mkdir(parents=True, exist_ok=False)
    results = []
    for family in FAMILIES:
        for year in (2023, 2024, 2025):
            receipts = {}
            bundle = Path(suite['bundle_root']) / family
            manifest = json.loads((bundle / str(year) / 'manifest.json').read_text(encoding='utf-8'))
            panel = pd.read_parquet(bundle / 'panel.parquet', columns=['date', 'symbol'])
            bounds = manifest['partitions']['test']
            universe = panel.loc[panel.date.between(bounds['start'], bounds['end'])]
            for model in ('ridge', 'lightgbm', 'xgboost', 'mlp', 'gru'):
                job = jobs[f'{family}-{year}-{model}-{PRIMARY_SEED}']
                if job['status'] != 'COMPLETED':
                    raise ValueError('Fixed fusion requires every primary model to complete')
                path = Path(job['output']) / 'test_receipt.json'
                payload = json.loads(path.read_text(encoding='utf-8'))
                receipt = PredictionReceipt.load(path, expected_id=payload['receipt_id'])
                receipts[f'{family}-{model}'] = receipt
            for method in ('score', 'zscore', 'rank'):
                definition = ensemble_definition(family=family, method=method)
                result = fuse_predictions(definition, receipts, universe=universe,
                    experiment_id=f'{family}-{method}', window_id=str(year))
                destination = output / f'{family}-{year}-{method}'
                destination.mkdir()
                definition.save(destination / 'definition.json')
                result.receipt.save(destination / 'receipt.json')
                result.predictions.to_csv(destination / 'predictions.csv', index=False)
                result.contributions.to_parquet(destination / 'contributions.parquet', index=False)
                result.coverage.to_csv(destination / 'coverage.csv', index=False)
                results.append(dict(family=family, year=year, method=method,
                    definition_id=definition.definition_id, receipt_id=result.receipt.receipt_id))
    (output / 'fusions.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
    return results
