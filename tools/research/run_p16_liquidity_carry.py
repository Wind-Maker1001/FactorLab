"""Freeze, export and summarize P16 registered liquidity carry accounts."""
import argparse
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from factorlab.research import p16_liquidity_carry as study


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('freeze', 'export', 'report'), required=True)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--data', type=Path)
    parser.add_argument('--version')
    parser.add_argument('--terminal-funding', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--results', type=Path)
    parser.add_argument('--workers', type=int, default=1)
    args = parser.parse_args()
    if args.stage == 'freeze':
        if args.config is None or args.data is None:
            parser.error('freeze requires --config and --data')
        root = Path(__file__).resolve().parents[2]
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
        study.freeze(args.config, args.data, args.output, commit, args.version, args.terminal_funding)
    elif args.stage == 'export':
        if not 1 <= args.workers <= 16:
            parser.error('workers must be between 1 and 16')
        print(study.export(args.output, args.workers))
    else:
        if args.results is None:
            parser.error('report requires --results')
        study.report(args.output, args.results)


if __name__ == '__main__':
    main()
