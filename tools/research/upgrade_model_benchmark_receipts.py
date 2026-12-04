"""Upgrade preserved R01 exchanges using an explicit published contract checkout."""
import argparse
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contract-source', type=Path, required=True,
                        help='P20-03 checkout root containing src/factorlab/models/receipts.py')
    parser.add_argument('--suite', type=Path, required=True)
    parser.add_argument('--bundles', type=Path, required=True)
    parser.add_argument('--vendor-snapshot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root / 'src'), str(root)]
    import factorlab.models
    # Only the missing contract module comes from the external checkout.
    factorlab.models.__path__.insert(0, str(args.contract_source.resolve() / 'src/factorlab/models'))
    from factorlab.research.model_benchmark.receipt_upgrade import upgrade_suite
    summary = upgrade_suite(args.suite, args.bundles, args.vendor_snapshot, args.output)
    print(json.dumps(dict(receipts=len(summary['receipts']),
                          arms=len({r['arm'] for r in summary['receipts']}),
                          maturity_issues=sorted({r['maturity']['issue'] for r in summary['receipts']
                                                  if r['maturity']['issue']})), indent=2))


if __name__ == '__main__':
    main()
