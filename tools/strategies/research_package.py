"""Build and install an existing V2 StrategyPackage from frozen research."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from factorlab.strategies.package import install_package
from factorlab.strategies.research_handoff import build_research_package


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contract', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True,
                        help='JSON mapping logical names to path/sha256 receipts')
    parser.add_argument('--strategy-id', required=True)
    parser.add_argument('--strategy-version', required=True)
    parser.add_argument('--account-id', required=True)
    parser.add_argument('--execution-budget-usdt',
                        help='Requested execution allocation; does not authorize capital or change research parameters')
    parser.add_argument('--demo-only', action='store_true',
                        help='Use existing Demo validation admission without champion promotion')
    parser.add_argument('--code-commit', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--tracker', type=Path)
    parser.add_argument('--run-id')
    parser.add_argument('--install-root', type=Path)
    args = parser.parse_args(argv)
    if bool(args.tracker) != bool(args.run_id):
        parser.error('--tracker and --run-id must be supplied together')
    contract = json.loads(args.contract.read_text(encoding='utf-8'))
    artifacts = json.loads(args.artifacts.read_text(encoding='utf-8'))
    for receipt in artifacts.values():
        path = Path(receipt['path'])
        if not path.is_absolute():
            receipt['path'] = str(args.artifacts.resolve().parent / path)
    manifest = build_research_package(strategy_id=args.strategy_id,
        strategy_version=args.strategy_version, account_id=args.account_id,
        contract=contract, artifacts=artifacts, code_commit=args.code_commit,
        destination=args.output, tracker=args.tracker, run_id=args.run_id,
        execution_budget_usdt=args.execution_budget_usdt, demo_only=args.demo_only)
    result = dict(package_id=manifest['package_id'], archive=str(args.output.resolve()))
    if args.install_root is not None:
        installed, _ = install_package(args.output, args.install_root)
        result['installed'] = str(installed)
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
