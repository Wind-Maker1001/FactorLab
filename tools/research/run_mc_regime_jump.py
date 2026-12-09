"""Run bounded MC-03 close-only research; never connects to a trading venue."""
import argparse
import json
from pathlib import Path
import sys

from factorlab.experiments.mc_regime_jump import run_study
from factorlab.experiments.provenance import capture_provenance
from factorlab.research.regime_jump import PathPlan, RegimeConfig


if __package__:
    from .run_grid_monte_carlo import add_input_arguments, add_path_arguments, load_grid_inputs
else:
    from run_grid_monte_carlo import add_input_arguments, add_path_arguments, load_grid_inputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_input_arguments(parser)
    parser.add_argument('--threshold-as-of', required=True, help='observation-time prefix boundary, not acquisition time')
    add_path_arguments(parser)
    parser.add_argument('--baseline-config', required=True)
    parser.add_argument('--baseline-rules', required=True)
    parser.add_argument('--execution', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    config, rules, inputs, receipt = load_grid_inputs(args.snapshot, args.as_of, root=root,
        baseline_config=args.baseline_config, baseline_rules=args.baseline_rules)
    run_study(args.output, inputs=inputs, receipt=receipt, config=config, rules=rules,
        start=args.start, threshold_as_of=args.threshold_as_of, execution=json.loads(args.execution.read_text()),
        plan=PathPlan(n_paths=args.paths, n_steps=args.steps, batch_size=args.batch_size, seed=args.seed),
        regime_config=RegimeConfig(), code=capture_provenance(root)['code'], command=[sys.executable, *sys.argv])


if __name__ == '__main__':
    main()
