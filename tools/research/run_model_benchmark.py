"""Workstation preparation and cross-runtime execution for the frozen R01 study."""
import argparse
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('prepare', 'run', 'report'))
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--protocol', type=Path, required=True)
    parser.add_argument('--bundles', type=Path, required=True)
    parser.add_argument('--vendor-snapshot', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--fl-python', type=Path)
    parser.add_argument('--qlib-python', type=Path)
    parser.add_argument('--workers', type=int, default=2)
    parser.add_argument('--evidence', type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.source_root.resolve()))
    protocol = json.loads(args.protocol.read_text(encoding='utf-8'))
    if args.stage == 'prepare':
        if args.vendor_snapshot is None:
            parser.error('prepare requires --vendor-snapshot')
        from factorlab.research.model_benchmark.prepare import prepare_snapshot
        result = prepare_snapshot(args.vendor_snapshot, protocol, args.bundles)
    elif args.stage == 'run':
        if args.output is None or args.fl_python is None or args.qlib_python is None:
            parser.error('run requires --output, --fl-python and --qlib-python')
        from factorlab.research.model_benchmark.suite import run_suite
        result = run_suite(source_root=args.source_root, bundle_root=args.bundles,
                           protocol_path=args.protocol,
                           runtimes=dict(fl=args.fl_python, qlib=args.qlib_python),
                           output=args.output, workers=args.workers)
    else:
        if args.output is None or args.evidence is None:
            parser.error('report requires --output and --evidence')
        from factorlab.research.model_benchmark.summarize import summarize_suite
        from factorlab.research.model_benchmark.tracking import record_suite
        suite = json.loads((args.output / 'suite.json').read_text(encoding='utf-8'))
        result = summarize_suite(args.output, evidence=args.evidence)
        result['tracker'] = record_suite(args.output, protocol, commit=suite['source_commit'])
    print(json.dumps(result, indent=2, allow_nan=False))
    if args.stage == 'run' and any(job['status'] != 'COMPLETED' for job in result['jobs']):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
