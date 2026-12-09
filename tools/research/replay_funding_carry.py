"""Replay the original pinned targets and explicitly identified side diagnostics."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_economics import replay_window, save_replay
from factorlab.research.multi_mechanism import load_panel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--candidate', required=True)
    args = parser.parse_args()
    name = args.candidate
    definition_path = args.bundle / (name + '.json')
    data_path = args.bundle / (name + '.npz')
    definition = json.loads(definition_path.read_text(encoding='utf-8'))
    if file_hash(data_path) != definition['data_sha256']:
        raise ValueError('original pinned replay inputs changed')
    bars, funding = load_panel(data_path, definition)
    with np.load(data_path, allow_pickle=False) as data:
        targets = pd.DataFrame(data['targets_a'],
            index=pd.to_datetime(data['target_timestamps'], utc=True), columns=definition['symbols'])
    path = definition['replays'][0]
    args.output.mkdir(parents=True, exist_ok=False)
    for identity, weights in ((name, targets),
                              (name + '-long-only-diagnostic', targets.clip(lower=0)),
                              (name + '-short-only-diagnostic', targets.clip(upper=0))):
        result = replay_window(bars, funding, definition['rules'], weights,
            path['window'], definition, path['case'], output_level='full')
        output = args.output / identity
        save_replay(output, result)
        audit = audit_replay(result, funding, capital=definition['portfolio']['initial_capital_usdt'],
                             start=path['window'][0], end=path['window'][1])
        write_json(output / 'independent-audit.json', audit)
        if not audit['passed']:
            raise ValueError(identity + ': independent account audit failed')
        print(json.dumps(dict(identity=identity, metrics=result['metrics'],
                              independent_audit_passed=audit['passed'])), flush=True)


if __name__ == '__main__':
    main()
