"""Compare complete retained historical results, not only headline metrics."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import pickle
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from benchmark_p12_03 import assert_equal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    results = {}
    for version in ('v69', 'v179', 'v182'):
        # Inputs are locally generated benchmark results, never vendor pickles.
        with (args.baseline / (version + '.pickle')).open('rb') as stream:
            expected = pickle.load(stream)
        with (args.candidate / (version + '.pickle')).open('rb') as stream:
            actual = pickle.load(stream)
        if not expected.output_policy['complete_audit'] or not actual.output_policy['complete_audit']:
            raise ValueError('complete historical comparison requires Full results')
        assert_equal(actual, expected)
        results[version] = dict(complete_result_exact=True, daily_rows=len(actual.daily),
                                target_rows=len(actual.targets), fill_rows=len(actual.fills))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(results, stream, indent=2)
    print(json.dumps(results), flush=True)


if __name__ == '__main__':
    main()
