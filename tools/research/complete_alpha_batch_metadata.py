"""Add required admission dimensions to an unexecuted P14-04 replay bundle."""
import argparse
import json
from pathlib import Path
import shutil

import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--case', choices=['base', 'double_cost', 'execution_stress'], default='base')
    args = parser.parse_args()
    shutil.copytree(args.source, args.output)
    manifest = json.loads((args.output/'manifest.json').read_text())
    for task in manifest['tasks']:
        path = args.output/task['inputs']['definition']
        definition = json.loads(path.read_text())
        with np.load(args.output/task['inputs']['data'], allow_pickle=False) as data:
            definition['data_shape'] = dict(rows=len(data['timestamps']), assets=len(definition['symbols']))
        cases = dict(
            base=dict(fee_multiplier=1, slippage_multiplier=1, capacity_multiplier=1, fill_ratio=1, delay_bars=0),
            double_cost=dict(fee_multiplier=2, slippage_multiplier=2, capacity_multiplier=1, fill_ratio=1, delay_bars=0),
            execution_stress=dict(fee_multiplier=2, slippage_multiplier=2, capacity_multiplier=.5, fill_ratio=.5, delay_bars=1))
        for replay in definition['replays']:
            replay['case'] = dict(id=args.case, **cases[args.case])
        path.write_text(json.dumps(definition, indent=2)+'\n')


if __name__ == '__main__':
    main()
