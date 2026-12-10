"""Run bounded, offline MC-02 conditional tail reliability research."""
import argparse
import json
import sys
from pathlib import Path
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules
from factorlab.research.paper import D

from factorlab.experiments.mc_tail_reliability import run_reliability


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', required=True)
    parser.add_argument('--as-of', required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--budget-seconds', type=float, default=600.)
    parser.add_argument('--resamples', type=int, default=999)
    parser.add_argument('--steps', type=int, default=168)
    parser.add_argument('--batch-size', type=int, default=256)
    parser.add_argument('--grid-paths', type=int, default=2)
    parser.add_argument('--grid-config', type=Path, required=True)
    parser.add_argument('--grid-rules', type=Path, required=True)
    parser.add_argument('--execution', type=Path, required=True)
    args = parser.parse_args(argv)
    values = vars(args)
    values['execution'] = json.loads(values['execution'].read_text())
    values['config'] = GridConfig(**json.loads(values.pop('grid_config').read_text()))
    values['rules'] = GridRules(**{k: D(v) for k, v in json.loads(values.pop('grid_rules').read_text()).items()})
    result = run_reliability(**vars(args), command=[sys.executable, *sys.argv])
    print(json.dumps(dict(status=result['status'], cells=len(result['rows']),
        skipped=len(result['skipped']), elapsed_seconds=result['elapsed_seconds'],
        engineering_status=result['engineering_status'], financial_status=result['financial_status'])))


if __name__ == '__main__':
    main()
