"""Run frozen MC-05 offline Paper account research. NO LIVE MONEY."""
import argparse
import json
from pathlib import Path
import sys

from factorlab.experiments.grid_monte_carlo import historical_input
from factorlab.experiments.grid_paper import D
from factorlab.experiments.mc_grid_tail_convergence import run_study
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules


def definition_grid(definition):
    return (GridConfig(**definition['grid']),
            GridRules(**{key: D(value) for key, value in definition['rules'].items()}))


def frozen_inputs(snapshot, definition, config):
    inputs, receipt = historical_input(snapshot, definition['as_of'], config.initial_price)
    for field in ('data_version', 'bars_sha256'):
        if receipt[field] != definition['dataset'][field]:
            raise ValueError(f'frozen input identity differs: {field}')
    return inputs, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', required=True)
    parser.add_argument('--definition', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--max-workers', type=int, default=1,
                        help='independent offline account workers (1 to 8; default: 1)')
    args = parser.parse_args()
    definition = json.loads(Path(args.definition).read_text())
    config, rules = definition_grid(definition)
    inputs, receipt = frozen_inputs(args.snapshot, definition, config)
    run_study(args.output, inputs=inputs, receipt=receipt, config=config, rules=rules,
        definition=definition,
        command=[sys.executable, *sys.argv], max_workers=args.max_workers)


if __name__ == '__main__':
    main()
