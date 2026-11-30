"""Run bounded close-only Grid scenarios; never connects to a trading venue."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys

import pandas as pd

from factorlab.compute import ComputeConfig
from factorlab.experiments.grid_monte_carlo import historical_input, run_study
from factorlab.experiments.grid_paper import D
from factorlab.experiments.provenance import capture_provenance
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules


def add_input_arguments(parser):
    for name in ('snapshot', 'as-of', 'start', 'output'):
        parser.add_argument('--' + name, required=True)


def add_path_arguments(parser):
    for name, default in (('paths', 16), ('steps', 168), ('batch-size', 8), ('seed', 710)):
        parser.add_argument('--' + name, type=int, default=default)


def load_grid_inputs(snapshot, as_of, *, root=None,
                     baseline_config='configs/grid_paper_nvda_hourly.json',
                     baseline_rules='configs/grid_paper_nvda_rules.json', mode='geometric'):
    root = Path(__file__).resolve().parents[2] if root is None else root
    config = replace(GridConfig(**json.loads((root / baseline_config).read_text())), mode=mode)
    rules = GridRules(**{k: D(v) for k, v in json.loads((root / baseline_rules).read_text()).items()})
    inputs, receipt = historical_input(snapshot, as_of, config.initial_price)
    return config, rules, inputs, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_input_arguments(parser)
    add_path_arguments(parser)
    parser.add_argument('--device', choices=['cpu', 'gpu'], default='cpu')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    config, rules, inputs, receipt = load_grid_inputs(args.snapshot, args.as_of, root=root)
    if pd.Timestamp(args.start) <= pd.Timestamp(args.as_of):
        raise ValueError('scenario start must follow input as_of')
    code = capture_provenance(root)['code']
    run_study(args.output, inputs=inputs, receipt=receipt, config=config, rules=rules,
        start=args.start, n_paths=args.paths, n_steps=args.steps, batch_size=args.batch_size,
        seed=args.seed, compute=ComputeConfig(device=args.device), code=code,
        command=[sys.executable, *sys.argv])


if __name__ == '__main__':
    main()
