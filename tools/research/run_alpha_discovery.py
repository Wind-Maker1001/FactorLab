"""Compatibility CLI for the packaged Alpha discovery workflow."""
import argparse
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from factorlab.research import alpha_discovery as alpha_workflow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=['freeze', 'screen', 'test', 'account', 'export'], required=True)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--data', type=Path)
    parser.add_argument('--terminal-funding', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--candidate')
    parser.add_argument('--case', default='base')
    parser.add_argument('--window', default='test', choices=['research', 'validation', 'test'])
    args = parser.parse_args()
    if args.stage == 'freeze' and (args.config is None or args.data is None):
        parser.error('freeze requires --config and --data')
    root = Path(__file__).resolve().parents[2]
    args.commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
    getattr(alpha_workflow, args.stage)(args)


if __name__ == '__main__':
    main()
