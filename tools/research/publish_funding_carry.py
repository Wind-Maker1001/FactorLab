"""Publish compact numerical evidence without private runtime bindings."""
import argparse
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from factorlab.dataset.identity import file_hash
from factorlab.experiments.tracker import ExperimentTracker
from factorlab.research.automatic import write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--protocol', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    for directory, names in {
        'attribution-v1': ['attribution-summary.json', 'base-side-price-attribution.csv',
                           'double_cost-side-price-attribution.csv', 'execution_stress-side-price-attribution.csv'],
        'risk-v1': ['account-risk-summary.csv', 'account-risk-summary.json',
                   'replay-base-v1-negative_funding_sum_168-sides.csv'],
        'mechanisms-v1': ['summary.json', 'inference.csv', 'quantiles-summary.csv', 'protocol.json'],
    }.items():
        destination = args.output / directory
        destination.mkdir()
        for name in names:
            shutil.copyfile(args.evidence / directory / name, destination / name)
    protocol = json.loads((args.protocol / 'prospective-contract.json').read_text())
    activation = json.loads((args.protocol / 'activation.json').read_text())
    public_activation = {key: value for key, value in activation.items() if key != 'data_root'}
    write_json(args.output / 'prospective-contract.json', protocol)
    write_json(args.output / 'activation.json', public_activation)
    observations = sorted((args.protocol / 'observations').glob('*/waiting.json'))
    for path in observations:
        shutil.copyfile(path, args.output / ('initial-observation-' + path.parent.name + '.json'))
    tracker = ExperimentTracker(args.protocol / 'tracker')
    tracker.create_experiment('p15-r01-funding-carry', dict(
        model='FROZEN_NEGATIVE_FUNDING_SUM_168', parameters=protocol['config'],
        factors=[dict(factor_id='negative_funding_sum_168', version='1',
            definition_hash=protocol['source_identity']['src/factorlab/research/alpha_discovery.py'])],
        dataset=dict(initial_version=activation['data_version'],
                     protocol_sha256=file_hash(args.protocol / 'prospective-contract.json')),
        label=dict(days=3, execution='NEXT_OPEN'),
        windows=dict(train=None, validation=None, test=None),
        walk_forward=dict(mode='PROSPECTIVE_FIXED_START', start=activation['independent_start_utc'],
                          minimum_fresh_days=120), costs=protocol['original_config']['execution']))
    manifest = {path.relative_to(args.output).as_posix(): file_hash(path)
                for path in sorted(args.output.rglob('*')) if path.is_file()}
    write_json(args.output / 'artifact-manifest.json', manifest)
    print(json.dumps(dict(files=len(manifest), status='EVIDENCE_PUBLISHED')), flush=True)


if __name__ == '__main__':
    main()
