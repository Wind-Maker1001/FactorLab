"""Consume actual historical accounts through existing P19/P21 replay bridges."""
import argparse
from dataclasses import asdict, is_dataclass
from decimal import Decimal
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.research.strategy_component_study import search_evidence
from factorlab.research.strategy_package_receipts import consume_replay, analyze_replays


def encode(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, pd.DataFrame):
        return value.reset_index().to_json(orient='split', date_format='iso')
    if isinstance(value, pd.Series):
        return value.to_json(date_format='iso')
    if isinstance(value, (Decimal, pd.Timestamp, Path)):
        return str(value)
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(type(value).__name__)


def consume(prepared, results, output):
    report = json.loads((results / 'financial-results.json').read_text(encoding='utf-8'))
    receipts = []
    names = {}
    for record in report['candidates']:
        if record['status'] != 'COMPLETED':
            continue
        name = record['candidate_id']
        manifest = json.loads((prepared / record['manifest']).read_text(encoding='utf-8'))
        inputs = {key: prepared / value for key, value in manifest['tasks'][0]['inputs'].items()
                  if key != 'definition'}
        replay = results / name / 'local' / name
        receipt = consume_replay(replay, inputs, run_id=name)
        if not math.isclose(receipt.evidence['tca_fee'], receipt.evidence['ledger_fee'],
                            rel_tol=1e-12, abs_tol=1e-10):
            raise ValueError('fee ledger residual: ' + name)
        names[name] = receipt.strategy.identity.label
        receipts.append(receipt)
        print(json.dumps(dict(stage='consumed', candidate_id=name, fills=len(receipt.tca))), flush=True)
    records = dict(report, candidates=[dict(r, candidate_id=names.get(r['candidate_id'], r['candidate_id']))
                                     for r in report['candidates']])
    search = search_evidence(records, search_id='p22-02-complete-family',
        scope='all 25 declared attempts; historical reuse only',
        return_definition='daily independent account net return', cost_definition='explicit 2bps each side',
        window_id='historical-2018-2025', source_receipts={r.strategy.identity.label:r.evidence['identity']
                                                       for r in receipts})
    labels = [r.strategy.identity.label for r in receipts]
    analysis = analyze_replays(receipts, weights=pd.Series(1 / len(labels), index=labels),
        at=pd.Timestamp('2026-01-01T00:00:00Z'), search=search,
        bootstrap_options=dict(repetitions=100, mean_block_length=10))
    result = dict(schema_version=1, qualification='HISTORICAL_REUSE', independent_prospective=False,
        independent_accounts=len(receipts), evidence=[r.evidence for r in receipts], analysis=analysis)
    output.write_text(json.dumps(result, default=encode, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps(dict(stage='completed', accounts=len(receipts), search_status=analysis['search_status'])), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('prepared', 'results', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    consume(**vars(parser.parse_args()))
