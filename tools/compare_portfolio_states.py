"""Compare complete serialized portfolio states across execution platforms."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from factorlab.trading.storage import decode


def compare(left, right, path='', differences=None):
    differences = [] if differences is None else differences
    if isinstance(left, dict) and isinstance(right, dict):
        if left.keys() != right.keys():
            raise AssertionError(f'{path}: different keys')
        for key in left:
            compare(left[key], right[key], f'{path}/{key}', differences)
    elif isinstance(left, (list, tuple)) and isinstance(right, type(left)):
        if len(left) != len(right):
            raise AssertionError(f'{path}: different lengths')
        for index, (a, b) in enumerate(zip(left, right)):
            compare(a, b, f'{path}/{index}', differences)
    elif left != right:
        if isinstance(left, (float, Decimal)) and isinstance(right, type(left)):
            differences.append(dict(path=path, absolute_error=float(abs(left - right))))
        else:
            raise AssertionError(f'{path}: {left!r} != {right!r}')
    return differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--absolute-tolerance', type=float, default=1e-12)
    args = parser.parse_args()
    differences = compare(decode(json.loads(args.baseline.read_text(encoding='utf-8'))),
                          decode(json.loads(args.candidate.read_text(encoding='utf-8'))))
    maximum = max((d['absolute_error'] for d in differences), default=0.)
    report = dict(baseline=str(args.baseline), candidate=str(args.candidate),
                  differences=differences, maximum_absolute_error=maximum,
                  absolute_tolerance=args.absolute_tolerance,
                  passed=maximum <= args.absolute_tolerance)
    args.output.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report), flush=True)
    if not report['passed']:
        raise AssertionError('portfolio state discrepancy exceeds tolerance')


if __name__ == '__main__':
    main()
