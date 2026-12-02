"""Build version-specific module weights from complete successful CI artifacts."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from statistics import median
import xml.etree.ElementTree as ET


def sample(root, version):
    modules = defaultdict(float)
    counts = defaultdict(int)
    seen = set()
    receipts = []
    for folder in sorted(root.glob('extended-' + version + '-shard-*/current')):
        receipt = json.loads((folder / 'receipt.json').read_bytes())
        selection = json.loads((folder / 'selection.json').read_bytes())
        execution = json.loads((folder / 'execution.json').read_bytes())
        expected = selection['selected']
        if (receipt['status'] != 'PASS' or receipt['exit_code'] != 0
                or not receipt['validation_inputs_unchanged']
                or execution['exit_code'] != 0 or execution['collection_errors']
                or execution['report_errors']
                or sorted(execution['started']) != sorted(expected)
                or sorted(execution['completed']) != sorted(expected)
                or any(phases != dict(setup='passed', call='passed', teardown='passed')
                       for phases in execution['reports'].values())
                or set(execution['reports']) != set(expected)
                or seen.intersection(expected)):
            raise ValueError('source execution incomplete or failed: ' + str(folder))
        seen.update(expected)
        identities = {}
        for node in expected:
            module, _, qualified = node.partition('::')
            name, bracket, parameter = qualified.partition('[')
            parts = name.split('::')
            key = ('.'.join([module[:-3].replace('/', '.'), *parts[:-1]]),
                   parts[-1] + bracket + parameter)
            identities[key] = node
        cases = list(ET.parse(folder / 'tests.xml').getroot().iter('testcase'))
        observed = []
        for case in cases:
            node = identities[(case.get('classname'), case.get('name'))]
            seconds = float(case.attrib['time'])
            if (not math.isfinite(seconds) or seconds < 0
                    or any(case.find(tag) is not None for tag in ('failure', 'error', 'skipped'))):
                raise ValueError('invalid successful JUnit duration')
            module = node.split('::')[0]
            modules[module] += seconds
            counts[module] += 1
            observed.append(node)
        if sorted(observed) != sorted(expected):
            raise ValueError('JUnit selection mismatch')
        receipts.append(dict(artifact=folder.parent.name, run=receipt['github_run_id'],
                             subject=receipt['subject_sha'], python=receipt['python'],
                             platform=receipt['platform'], shard=receipt['shard'],
                             shard_count=receipt['shard_count'],
                             elapsed_seconds=receipt['elapsed_seconds'],
                             test_count=len(expected)))
    if (not receipts or len(receipts) != receipts[0]['shard_count']
            or {r['shard'] for r in receipts} != set(range(len(receipts)))
            or any((r['run'], r['subject'], r['python'], r['platform']) !=
                   (receipts[0]['run'], receipts[0]['subject'], receipts[0]['python'],
                    receipts[0]['platform']) for r in receipts)
            or seen != set(selection['current'])):
        raise ValueError('incomplete source shards or inconsistent environment')
    return dict(module_seconds=dict(modules), module_nodes=dict(counts), receipts=receipts)


def build(roots):
    versions = {}
    for version in ('3.13', '3.14'):
        samples = [sample(root, version) for root in roots]
        environments = {s['receipts'][0]['platform'].split('-')[0] for s in samples}
        if len(environments) != 1:
            raise ValueError('do not mix OS families in a timing profile')
        values = defaultdict(list)
        for measured in samples:
            for module, seconds in measured['module_seconds'].items():
                values[module].append(seconds)
        latest = samples[-1]
        receipt = latest['receipts'][0]
        versions[version] = dict(
            source_run='https://github.com/Wind-Maker1001/FactorLab/actions/runs/' + receipt['run'],
            source_artifact=[r['artifact'] for r in latest['receipts']],
            subject_sha=receipt['subject'], python=receipt['python'],
            test_count=sum(latest['module_nodes'].values()),
            aggregation='median of per-run JUnit setup+call+teardown module totals',
            profile=dict(os=next(iter(environments)), runner='windows-latest'),
            samples=[s['receipts'] for s in samples],
            module_sample_count={m: len(v) for m, v in sorted(values.items())},
            module_node_count=latest['module_nodes'],
            module_seconds={m: round(median(v), 6) for m, v in sorted(values.items())})
    return dict(schema='FACTORLAB_MEASURED_MODULE_TIMINGS_V2', versions=versions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts', nargs='+', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(build(args.artifacts), indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
