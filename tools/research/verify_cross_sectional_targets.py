"""Compare all frozen target controls against the preserved original implementation."""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import numpy as np
import pandas as pd
from factorlab.research.cross_sectional_portfolios import candidate_registry, construct_targets


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--contract', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location('original_targets', args.reference)
    reference = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reference)
    random = np.random.default_rng(1105)
    index = pd.date_range('2023-01-01', periods=90, tz='UTC')
    values = random.normal(size=(90, 26)).round(1)
    values[random.random(values.shape) < .1] = np.nan
    scores = pd.DataFrame(values, index=index)
    vol = pd.DataFrame(random.uniform(.01, .1, values.shape), index=index)
    beta = pd.DataFrame(random.uniform(.1, 2., values.shape), index=index)
    vol.iloc[::7, 0] = np.nan
    beta.iloc[::5, 2] = np.nan
    contract = json.loads(args.contract.read_text())
    rows = []
    for item in candidate_registry(contract):
        start = time.perf_counter()
        old = reference.construct_targets(scores, vol, beta, **item['parameters'])
        old_seconds = time.perf_counter()-start
        start = time.perf_counter()
        new = construct_targets(scores, vol, beta, **item['parameters'])
        new_seconds = time.perf_counter()-start
        pd.testing.assert_frame_equal(old, new, check_exact=True)
        rows.append(dict(id=item['id'], old_seconds=old_seconds, new_seconds=new_seconds, exact=True))
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(rows, stream, indent=2)
    print(json.dumps(dict(variants=len(rows), exact=True,
        speedup=sum(r['old_seconds'] for r in rows)/sum(r['new_seconds'] for r in rows))), flush=True)
