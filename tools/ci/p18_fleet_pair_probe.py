"""Capture actual package compatibility pairs without writing admission records."""
import argparse
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--previous-source', type=Path, required=True)
    parser.add_argument('--candidate-source', type=Path, required=True)
    parser.add_argument('--packages', type=Path, required=True)
    parser.add_argument('--python', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.source_root / 'src'), str(args.source_root)]
    from factorlab.strategies.package import read_package
    from factorlab.strategies.runtime_migration import require_compatible
    from factorlab.trading.storage import dumps
    from tools.migrate_p16_04_runtime import boundary_policy_probe
    results = []
    for package in sorted(args.packages.iterdir()):
        if not package.is_dir():
            continue
        manifest, _ = read_package(package)
        options = dict(demo_validation=True)
        previous, old_closure = boundary_policy_probe(args.python, package,
            source_root=args.previous_source, **options)
        candidate, new_closure = boundary_policy_probe(args.python, package,
            source_root=args.candidate_source, **options)
        try:
            require_compatible(previous, candidate, manifest)
        except ValueError as error:
            refusal = str(error)
        else:
            refusal = None
        results.append(dict(package_id=manifest['package_id'], previous=previous,
            candidate=candidate, previous_closure=sorted(old_closure),
            candidate_closure=sorted(new_closure), generic_refusal=refusal,
            source_differences={key: [previous['sources'].get(key), candidate['sources'].get(key)]
                for key in previous['sources'].keys() | candidate['sources'].keys()
                if previous['sources'].get(key) != candidate['sources'].get(key)}))
        args.output.write_text(dumps(results) + '\n')
        print(json.dumps(dict(package_id=manifest['package_id'], refusal=refusal)), flush=True)


if __name__ == '__main__':
    main()
