"""Queue Demo validation packages under the existing official Demo owner lock."""
import argparse
from contextlib import closing
import json
from pathlib import Path

from factorlab.integrations.binance_futures_trading.demo_runtime import operator_lock
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.package import demo_validation_candidate, install_package


def activate(root, prepared, *, expected_active=None):
    identities = json.loads((prepared / 'packages.json').read_text(encoding='utf-8'))
    requests = {}
    with operator_lock(root), closing(DeploymentStore(root / 'strategy-deployment.sqlite3',
                                                      demo_validation=True)) as registry:
        for identity in identities:
            binding = identity['binding']
            _, manifest = install_package(prepared / identity['archive'], root / 'strategy-releases')
            if manifest['package_id'] != identity['package_id']:
                raise ValueError('prepared package identity differs')
            registry.register_instance(binding)
            with closing(registry.for_instance(binding['instance_id'])) as view:
                candidate = demo_validation_candidate(binding, manifest,
                    expected_active=None if expected_active is None else expected_active[binding['instance_id']],
                    selection_id='p10-12-demo-' + binding['instance_id'] + '-' + manifest['package_id'])
                requests[binding['instance_id']] = view.request(manifest, candidate)
    return dict(validation_requests=requests, champion_promoted=False, capital_applied=False,
                official_orders_submitted=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--prepared', type=Path, required=True)
    parser.add_argument('--expected-active', type=Path)
    args = parser.parse_args()
    expected = None if args.expected_active is None else json.loads(args.expected_active.read_text(encoding='utf-8'))
    print(json.dumps(activate(args.state_root, args.prepared, expected_active=expected), sort_keys=True))
