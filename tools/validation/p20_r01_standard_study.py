"""Prepare or launch the frozen standard study via registered research tasks."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'suite', 'fusion'])
    parser.add_argument('--source', type=Path)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--runtime', type=Path, default=Path(sys.executable))
    parser.add_argument('--protocol', type=Path, default=ROOT / 'configs/research/p20_r01_standard.json')
    args = parser.parse_args()
    if args.action == 'prepare':
        from factorlab.research.model_benchmark.standard_prepare import prepare_standard
        result = prepare_standard(args.source, args.protocol, args.bundle)
    elif args.action == 'fusion':
        from factorlab.research.model_benchmark.standard_fusion import publish_fusions
        result = publish_fusions(args.bundle, args.output)
    else:
        from factorlab.research.model_benchmark.standard_suite import run_standard_suite
        result = run_standard_suite(source_root=ROOT / 'src', bundle_root=args.bundle,
            protocol_path=args.protocol, runtime=args.runtime, output=args.output)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
