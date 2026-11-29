"""Source-bound P11-05 neutrality impact, freeze and differential replay."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))

from factorlab.research.cross_sectional_remediation import (
    freeze_remediation, run_impact, run_replay,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', required=True, choices=('impact', 'freeze', 'replay'))
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--data', type=Path)
    parser.add_argument('--definition', type=Path)
    parser.add_argument('--factor-root', type=Path)
    parser.add_argument('--original-root', type=Path)
    parser.add_argument('--comparison-family', type=Path)
    parser.add_argument('--workers', type=int, default=12)
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    if args.stage == 'impact':
        for name in ('data', 'definition', 'factor_root', 'original_root'):
            if getattr(args, name) is None:
                parser.error('--'+name.replace('_', '-')+' is required for impact')
        run_impact(args.data, args.definition, args.factor_root, args.original_root,
                   args.output, resume=args.resume)
    elif args.stage == 'freeze':
        if args.comparison_family is None:
            parser.error('--comparison-family is required for freeze')
        freeze_remediation(args.output, args.comparison_family)
    else:
        if not 1 <= args.workers <= 16:
            parser.error('--workers must lie in [1, 16]')
        run_replay(args.output, workers=args.workers, resume=args.resume)


if __name__ == '__main__':
    main()
