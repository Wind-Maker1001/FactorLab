"""Compare research and ledger evidence and optionally append a Tracker run."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from factorlab.experiments.execution_comparison import compare_execution, daily_csv_source
from factorlab.experiments.tracker import ExperimentTracker


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True,
                        help='JSON: identity, window, research, execution; sources may be daily_csv specifications')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--tracker', type=Path)
    parser.add_argument('--experiment-id')
    parser.add_argument('--run-id')
    parser.add_argument('--run-metadata', type=Path,
                        help='JSON append_run arguments: code, environment, command, status, etc.')
    args = parser.parse_args(argv)
    if any((args.tracker, args.experiment_id, args.run_id, args.run_metadata)) and not all(
            (args.tracker, args.experiment_id, args.run_id, args.run_metadata)):
        parser.error('Tracker append requires tracker, experiment-id, run-id and run-metadata')
    payload = json.loads(args.input.read_text(encoding='utf-8'))
    artifacts = {'comparison_input': {'path': str(args.input.resolve())},
                 'execution_comparison': {'path': str(args.output.resolve())}}
    for key in ('research', 'execution'):
        source = payload[key]
        if 'daily_csv' in source:
            spec = dict(source['daily_csv'])
            path = Path(spec.pop('path'))
            if not path.is_absolute():
                path = args.input.resolve().parent / path
            payload[key] = daily_csv_source(path, identity=source['identity'], window=source['window'], **spec)
            artifacts[key + '_daily_csv'] = {'path': str(path.resolve())}
    report = compare_execution(**payload, artifacts=artifacts)
    metadata = None
    if args.run_metadata:
        metadata = json.loads(args.run_metadata.read_text(encoding='utf-8'))
        if set(metadata) & set(report):
            raise ValueError('Run metadata must not override comparison evidence')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
    if args.tracker:
        ExperimentTracker(args.tracker).append_run(args.experiment_id, args.run_id, **metadata, **report)
    print(json.dumps(report, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
