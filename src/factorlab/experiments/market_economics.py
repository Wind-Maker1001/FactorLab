"""Portable research binding and registered CPU consumer for market economics."""
import argparse
from decimal import Decimal
import json
from pathlib import Path
import shutil

from factorlab.experiments.research_tasks import relative_path


def validate_definition(value):
    required = {'schema_version', 'venues', 'base_quantity', 'capital_per_venue',
                'report_currency', 'directions', 'scenarios'}
    if set(value) != required or value['schema_version'] != 1:
        raise ValueError('unsupported economics definition')
    if len(value['venues']) != 2 or len({v['venue'] for v in value['venues']}) != 2:
        raise ValueError('two independent venues required')
    for venue in value['venues']:
        if set(venue) != {'venue', 'version', 'symbol'} or venue['venue'] not in {'gate', 'bitget'}:
            raise ValueError('unsupported venue binding')
        if not venue['symbol'].startswith(venue['venue'].upper() + '__'):
            raise ValueError('symbol identity differs from declared venue')
        for key in ('version', 'symbol'):
            relative_path(venue[key])
            if '/' in venue[key]:
                raise ValueError('venue identity must be a single segment')
    for key in ('base_quantity', 'capital_per_venue'):
        number = Decimal(value[key])
        if not number.is_finite() or number <= 0:
            raise ValueError('positive economics quantity/capital required')
    if not isinstance(value['report_currency'], str) or not value['report_currency']:
        raise ValueError('explicit report currency required')
    if not value['directions'] or any(d not in ([1, -1], [-1, 1], [1, 1], [-1, -1]) for d in value['directions']):
        raise ValueError('two explicit long/short directions required')
    if not value['scenarios']:
        raise ValueError('explicit cost scenarios required')
    ids = set()
    fields = {'id', 'fee_rate', 'impact_bps', 'financing_apr', 'borrow_apr', 'cash_interest_apr',
              'base_lot', 'price_tick', 'exposure_multiplier', 'report_fx'}
    for scenario in value['scenarios']:
        if set(scenario) != fields or not isinstance(scenario['id'], str) or not scenario['id'] or scenario['id'] in ids:
            raise ValueError('unique explicit scenario identity and fields required')
        ids.add(scenario['id'])
        for key in fields - {'id', 'report_fx'}:
            number = Decimal(scenario[key])
            if not number.is_finite() or number < 0 or (key in {'base_lot', 'price_tick', 'exposure_multiplier'} and number == 0):
                raise ValueError('invalid economic scenario number: ' + key)
        if Decimal(scenario['fee_rate']) >= 1:
            raise ValueError('fee rate must be below one')
        fx = scenario['report_fx']
        if fx is not None:
            if set(fx) != {'start', 'end'}:
                raise ValueError('FX sensitivity requires start and end')
            if any(not Decimal(x).is_finite() or Decimal(x) <= 0 for x in fx.values()):
                raise ValueError('positive finite FX sensitivity required')
    return value


def validate_inputs(inputs):
    from factorlab.research.data_versions import DataVersionStore
    definition = validate_definition(json.loads(Path(inputs['definition']).read_text(encoding='utf-8')))
    expected, roots = {'definition'}, {}
    for binding in definition['venues']:
        venue = binding['venue']
        marker = Path(inputs[venue + '_data']).resolve()
        if marker.name != binding['version'] + '.json' or marker.parent.name != 'versions':
            raise ValueError('economics data must bind its pinned version marker')
        root = marker.parent.parent
        manifest = DataVersionStore(root).manifest(binding['version'])
        if binding['symbol'] not in manifest['symbols']:
            raise ValueError('economic symbol missing from version')
        expected.add(venue + '_data')
        partitions = [p for key, p in sorted(manifest['partitions'].items())
                      if key.split('/')[0] == binding['symbol']]
        for i, partition in enumerate(partitions):
            name = venue + '_partition_' + str(i)
            expected.add(name)
            if Path(inputs[name]).resolve() != (root / relative_path(partition['path'])).resolve():
                raise ValueError('partition binding differs from pinned version')
        roots[venue] = root
    if set(inputs) != expected:
        raise ValueError('declare exactly definition, version markers and selected partitions')
    return definition, roots


def admission_bytes(inputs):
    validate_inputs(inputs)
    from pyarrow.parquet import ParquetFile
    rows = sum(ParquetFile(path).metadata.num_rows for path in inputs.values() if Path(path).suffix == '.parquet')
    definition = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    cases = len(definition['scenarios']) * len(definition['directions'])
    return 128 * 1024**2 + rows * (512 + cases * 512)


def run_market_economics(inputs, output):
    from factorlab.experiments.research_batch import save
    from factorlab.research.market_economics.data import load_venue
    from factorlab.research.market_economics.study import run_study
    definition, roots = validate_inputs(inputs)
    venues = [load_venue(roots[v['venue']], v['version'], v['symbol']) for v in definition['venues']]
    study = run_study(venues, definition)
    import psutil
    import sys
    memory = psutil.Process().memory_info()
    study['performance'] = dict(study_wall_seconds=study['elapsed_seconds'],
        resident_bytes_after_computation=memory.rss,
        peak_working_set_bytes=memory.peak_wset if sys.platform == 'win32' else None)
    save(Path(output) / 'definition.json', definition)
    save(Path(output) / 'study.json', study)
    return dict(entry='market_economics', qualification=study['qualification'],
                cases=len(study['cases']), shared_funding_times=study['shared_funding_times'],
                elapsed_seconds=study['elapsed_seconds'])


def prepare(definition_path, roots, output, commit):
    from factorlab.experiments.research_batch import save
    from factorlab.research.data_versions import DataVersionStore
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    definition = validate_definition(json.loads(Path(definition_path).read_text(encoding='utf-8')))
    save(output / 'definition.json', definition)
    inputs = {'definition': 'definition.json'}
    for binding in definition['venues']:
        venue, version, symbol = binding['venue'], binding['version'], binding['symbol']
        root = Path(roots[venue])
        manifest = DataVersionStore(root).manifest(version)
        paths = [f'versions/{version}.json'] + [p['path'] for k, p in sorted(manifest['partitions'].items()) if k.split('/')[0] == symbol]
        for i, path in enumerate(paths):
            relative_path(path)
            destination = output / venue / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / path, destination)
            name = venue + ('_data' if i == 0 else '_partition_' + str(i - 1))
            inputs[name] = venue + '/' + path
    manifest = dict(schema_version=1, commit=commit, timeout_seconds=600, budget_cu=0,
        tasks=[dict(id='carry-economics', entry='market_economics', parameters={}, inputs=inputs,
                    device='cpu', memory_budget_mb=2048, gpu_memory_limit_mb=None,
                    timeout_seconds=480, outputs=['definition.json', 'study.json'])])
    save(output / 'manifest.json', manifest)
    return output / 'manifest.json'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare')
    p.add_argument('--definition', required=True)
    p.add_argument('--gate-root', required=True)
    p.add_argument('--bitget-root', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--commit', required=True)
    args = parser.parse_args()
    if args.command == 'prepare':
        prepare(args.definition, {'gate': args.gate_root, 'bitget': args.bitget_root}, args.output, args.commit)


if __name__ == '__main__':
    main()
