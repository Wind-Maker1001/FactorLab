"""Build a private signal release from explicit deployment inputs."""
import argparse
import json
from pathlib import Path

from factorlab.strategies.signal_package import build_signal_package, build_signal_plan


def main():
    batch = argparse.ArgumentParser(add_help=False)
    batch.add_argument('--build-plan', type=Path)
    selected, remaining = batch.parse_known_args()
    if selected.build_plan is not None:
        if remaining:
            batch.error('--build-plan cannot be combined with individual build arguments')
        print(json.dumps(build_signal_plan(selected.build_plan)))
        return
    parser = argparse.ArgumentParser(description=__doc__, parents=[batch])
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--allowlist', type=Path, required=True, help='JSON array of relative runtime files')
    parser.add_argument('--configuration', type=Path, required=True)
    parser.add_argument('--signal-module', required=True)
    parser.add_argument('--signal-function', default='calculate_signal')
    parser.add_argument('--dependencies', type=Path, help='JSON array of exact name==version dependencies')
    parser.add_argument('--account-id', required=True)
    parser.add_argument('--capital', required=True)
    parser.add_argument('--code-commit', required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--destination', type=Path, required=True)
    args = parser.parse_args()
    manifest = build_signal_package(private_source=args.source,
        source_files=json.loads(args.allowlist.read_text(encoding='utf-8')),
        signal_module=args.signal_module, signal_function=args.signal_function,
        configuration=json.loads(args.configuration.read_text(encoding='utf-8')),
        account_id=args.account_id, capital=args.capital, code_commit=args.code_commit,
        evidence=json.loads(args.evidence.read_text(encoding='utf-8')), destination=args.destination,
        dependencies=json.loads(args.dependencies.read_text(encoding='utf-8')) if args.dependencies else ())
    print(json.dumps({'package_id': manifest['package_id'], 'destination': str(args.destination)}))


if __name__ == '__main__':
    main()
