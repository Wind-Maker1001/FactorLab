"""Execute source-bound P16 basis bundles through the existing registered runner."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))

from factorlab.dataset.identity import file_hash
from factorlab.research.cross_sectional_registered import run_registered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--definitions',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    binding = json.loads((args.definitions/'source-binding.json').read_text())
    for path,digest in binding.items():
        if file_hash(ROOT/path)!=digest:
            raise ValueError('frozen execution source changed: '+path)
    manifest = json.loads((args.definitions/'manifest.json').read_text())
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/'execution-source.json').write_text(json.dumps(dict(
        baseline_commit=manifest['commit'], source_sha256=binding,
        executor='LOCAL_SOURCE_BOUND_REGISTERED_CPU_NOT_BASELINE_WHEEL'),indent=2))
    for task in manifest['tasks']:
        run_registered(args.definitions/task['inputs']['definition'],
            args.definitions/task['inputs']['data'],args.output/task['id'],
            device='cpu',commit=manifest['commit'],workers=3)
        print(task['id'],flush=True)


if __name__=='__main__':
    main()
