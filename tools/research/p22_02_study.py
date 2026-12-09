"""Build unchanged-source component variants and execute independent Runner tasks."""
import argparse
from dataclasses import asdict
from importlib.metadata import version
import json
from pathlib import Path

from factorlab.research.strategy_component_study import prepare_study, run_study


def prepare(inputs, source, output, *, commit, symbols, calendar_id, capital='100000',
            candidate_ids=None):
    # The example is caller-owned trusted source, not a Runner-submitted callable.
    import importlib.util
    spec = importlib.util.spec_from_file_location('composed_example', source / 'composed.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def manifest(configuration):
        description = asdict(module.ComposedMomentum(**configuration).describe())
        requirements = {key: description[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
        requirements['capital']['requested'] = str(requirements['capital']['requested'])
        return dict(schema_version=2, interface='FACTORLAB_DECISION_V2',
            strategy_id=description['strategy_id'], strategy_version=description['version'],
            market=description['market'], account_id=description['account_id'],
            symbols=description['symbols'], execution_mode=description['decision_kind'],
            requirements=requirements, code_commit=commit, entrypoint='composed:ComposedMomentum',
            configuration=configuration, evidence={'source_kind': 'HISTORICAL_REUSE'},
            migration='wait_flat', dependencies=[name + '==' + version(name)
                for name in ('factorlab', 'numpy', 'pandas')], files={'composed.py': ''})

    candidates = []
    for lookback in (10, 20, 40):
        for direction in (1, -1):
            for trend_filter in (False, True):
                for cadence in (5, 20):
                    coordinates = dict(lookback=lookback, direction=direction,
                                       trend_filter=trend_filter, rebalance_every=cadence)
                    configuration = dict(symbols=symbols, calendar_id=calendar_id,
                        capital=capital, second_window=60, count=2, gross='.8',
                        per_name_cap='.4', band='.01', **coordinates)
                    candidates.append(dict(candidate_id='variant_' + str(len(candidates)).zfill(2),
                        configuration=configuration, coordinates=coordinates, selectable=True))
    invalid = dict(candidates[0]['configuration'], lookback=0)
    candidates.append(dict(candidate_id='invalid_window', configuration=invalid,
        coordinates={'lookback': 0}, selectable=True))
    if candidate_ids is not None:
        declared = {record['candidate_id']: record for record in candidates}
        candidates = [declared[name] for name in candidate_ids]
    paths = {path.stem: path for path in inputs.glob('*.json')
             if path.stem in {'definition', 'bars', 'calendar', 'securities', 'fees',
                              'actions', 'benchmark', 'historical_provenance',
                              'reference_observations', 'model_receipts'}}
    return prepare_study(source, manifest, candidates, paths, output, commit=commit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    build = commands.add_parser('prepare')
    for name in ('inputs', 'source', 'output'):
        build.add_argument('--' + name, type=Path, required=True)
    build.add_argument('--commit', required=True)
    build.add_argument('--symbols', nargs='+', required=True)
    build.add_argument('--calendar-id', required=True)
    build.add_argument('--capital', default='100000')
    build.add_argument('--candidate-ids', nargs='+')
    execute = commands.add_parser('run')
    execute.add_argument('--plan', type=Path, required=True)
    execute.add_argument('--output', type=Path, required=True)
    execute.add_argument('--workers', type=int, default=1)
    args = vars(parser.parse_args())
    command = args.pop('command')
    result = prepare(**args) if command == 'prepare' else run_study(
        args['plan'], args['output'], workers=args['workers'])
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
