"""Run a prepared manifest through installed Batch, Tracker and Catalog."""
import argparse
from copy import deepcopy
from importlib.resources import files
import json
from pathlib import Path
import sys

import factorlab
from factorlab.experiments.research_batch import run_batch
from factorlab.experiments.research_catalog import Catalog
from factorlab.experiments.tracker import ExperimentTracker


def accept(root, evidence):
    package = Path(factorlab.__file__).resolve()
    assert 'site-packages' in package.parts, package
    assert not Path.cwd().joinpath('src/factorlab').exists()
    build = json.loads(files('factorlab.resources').joinpath('research-build.json').read_text())
    for name in ('colab_job.py', 'colab_resources.py'):
        assert files('factorlab.resources').joinpath(name).is_file()
    manifest_path = root / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    assert manifest['commit'] == build['commit']
    failed = deepcopy(manifest['tasks'][0])
    failed.update(id='missing-output', outputs=[*failed['outputs'], 'missing.json'])
    manifest['tasks'].insert(0, failed)
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    output = root / 'batch'
    report = run_batch(manifest_path, output)
    states = [row['state'] for row in report['outcomes']]
    assert states == ['FAILED', 'SUCCEEDED', 'SUCCEEDED'], report
    tracker = ExperimentTracker(output / 'tracker')
    records = tracker.query(model='fixed_income', status='SUCCEEDED')
    assert len(records) == 2
    for record in records:
        assert record['payload']['run']['validation']['strict_reuse']['supported'] is False
    catalog = Catalog(root / 'catalog.sqlite', create=True)
    catalog.configure(dict(interface_version=1, roots=[dict(id='acceptance', path=str(root))],
                           sources=[dict(id='batch', kind='tracker', root='acceptance', path='batch/tracker')]))
    refresh = catalog.refresh()
    assert refresh['complete'], refresh
    discovered = catalog.results()['records']
    assert {row['reference']['run_id'] for row in discovered} == {
        'missing-output-start', 'missing-output', 'controlled-start', 'controlled',
        'qualification-start', 'qualification'}
    result = dict(commit=build['commit'], python=sys.version, installed_package=str(package),
                  task_states=states, tracker_successful_records=len(records), catalog_records=len(discovered),
                  catalog_complete=refresh['complete'], strict_reuse_supported=False,
                  qualifications=sorted({r['payload']['run']['validation']['financial_qualification'] for r in records}),
                  colab_resources=['colab_job.py', 'colab_resources.py'])
    evidence.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('evidence', type=Path)
    args = parser.parse_args()
    accept(args.root.resolve(), args.evidence.resolve())
