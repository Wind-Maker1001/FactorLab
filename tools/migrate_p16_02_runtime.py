"""Qualify an exact signed-futures accounting transition, not financial equivalence."""
import argparse
from contextlib import closing, nullcontext
from copy import copy, deepcopy
import json
from pathlib import Path
import sqlite3
import sys

from factorlab.integrations.binance_futures_trading.demo_runtime import operator_lock
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.loader import SOURCE_ROOT
from factorlab.strategies.runtime_migration import _events, require_compatible, require_drained
from factorlab.trading.storage import decode
from tools.migrate_p16_01_binance_recovery import policy_probe


QUALIFICATION = 'P16_02_SIGNED_FUTURES_ACCOUNTING'
PACKAGES = {
    'p10-12-binance-one-reset-20261128': '472fa7508a957e10bc3dd98e065a4c5904732af6d0a8a96f38eeec4fb3c3dfb0',
    'p10-12-binance-two-reset-20261128': '9f2b272ef0cf96a2da7aafddf95a857b7bfbfabf6830c0e27c22b4011c679c2d',
}
BINANCE_MODULES = frozenset('account adapter demo_instance_capability demo_instance_execution '
    'demo_instance_exit_budget demo_instance_host demo_portfolio_adapter demo_runtime demo_session force_orders '
    'intervention protocol tradfi_tasks demo_portfolio_consumer demo_instance_owner'.split())


def qualify(previous, replacement, manifest, old_closure, new_closure, transition):
    """Bind reviewed source endpoints; retain ordinary identity checks elsewhere."""
    if transition['qualification'] != QUALIFICATION or transition['packages'] != PACKAGES:
        raise ValueError('exact P16-02 original package population required')
    if manifest['package_id'] not in PACKAGES.values():
        raise ValueError('original package required')
    if (old_closure != set(transition['previous_closure'])
            or new_closure != set(transition['replacement_closure'])):
        raise ValueError('unsupported exact compute closure transition')
    pairs = transition['source_pairs']
    changed = {name for name in previous['sources'].keys() | replacement['sources'].keys()
               if previous['sources'].get(name) != replacement['sources'].get(name)}
    if not changed or changed != set(pairs):
        raise ValueError('exact changed source population required')
    normalized = deepcopy(replacement)
    prefix = 'factorlab.integrations.binance_futures_trading.'
    for name, pair in pairs.items():
        if not (name.startswith('factorlab.trading.')
                or name == 'factorlab.strategies.target_math'
                or name.startswith(prefix) and name[len(prefix):] in BINANCE_MODULES):
            raise ValueError('source outside P16-02 accounting scope: ' + name)
        if (previous['sources'].get(name), replacement['sources'].get(name)) != (
                pair['previous'], pair['replacement']):
            raise ValueError('unsupported exact source pair: ' + name)
        if pair['previous'] is None:
            normalized['sources'].pop(name, None)
        else:
            normalized['sources'][name] = pair['previous']
    require_compatible(previous, normalized, manifest)


def _read_registry(path):
    # DeploymentStore's normal constructor performs schema writes, so preflight
    # binds its existing read methods to a read-only connection instead.
    registry = DeploymentStore.__new__(DeploymentStore)
    registry.path = str(path)
    registry.db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    registry.db.row_factory = sqlite3.Row
    return registry


def migrate(root, previous_python, transition, *, previous_source, replacement_source=SOURCE_ROOT,
            check_only=False):
    root = Path(root).resolve(strict=True)
    if transition['qualification'] != QUALIFICATION or transition['packages'] != PACKAGES:
        raise ValueError('exact P16-02 original package population required')
    database = root / 'strategy-deployment.sqlite3'
    lock = nullcontext() if check_only else operator_lock(root)
    with lock, closing(_read_registry(database)) as registry:
        active = dict(registry.db.execute('SELECT instance_id,active FROM instance_deployment '
                                          'WHERE active IS NOT NULL'))
        if active != PACKAGES:
            raise ValueError('exact original active package population required')
        with closing(sqlite3.connect((root / 'portfolio.sqlite3').as_uri() + '?mode=ro', uri=True)) as capital:
            for payload, in capital.execute('SELECT payload FROM portfolio_risk_config'):
                limits = decode(json.loads(payload))['limits']
                if any(set(limits.get(kind) or {}) & PACKAGES.keys()
                       for kind in ('equity_margin', 'futures_margin')):
                    raise ValueError('original sleeves must retain cash-only authorization')
        prepared = []
        for owner, package_id in sorted(active.items()):
            view = copy(registry)
            view.instance_id = owner
            if (view.pending() is not None or view.activation_callback() is not None
                    or view.outstanding(package_id)):
                raise ValueError('stable fully acknowledged instance required: ' + owner)
            require_drained(view, package_id, _events(root, 'binance', view, package_id))
            manifest = view.manifest(package_id)
            package = root / 'strategy-releases' / package_id
            options = dict(demo_validation=manifest.get('validation_scope') == 'DEMO_ONLY')
            previous, old_closure = policy_probe(previous_python, package,
                source_root=previous_source, **options)
            replacement, new_closure = policy_probe(sys.executable, package,
                source_root=replacement_source, **options)
            qualify(previous, replacement, manifest, old_closure, new_closure, transition)
            prepared.append((owner, package_id, previous['binding'], replacement['binding']))
        if check_only:
            return [dict(instance_id=owner, package_id=package_id, qualification=QUALIFICATION,
                         previous_runtime_sha256=previous['runtime_sha256'],
                         runtime_sha256=replacement['runtime_sha256'], check_only=True)
                    for owner, package_id, previous, replacement in prepared]
        result = []
        with closing(DeploymentStore(database)) as writable:
            for owner, package_id, previous, replacement in prepared:
                with closing(writable.for_instance(owner)) as view:
                    created = view.admit_runtime_upgrade(package_id, previous, replacement)
                    result.append(dict(instance_id=owner, package_id=package_id,
                        qualification=QUALIFICATION, admission_created=created,
                        previous_runtime_sha256=previous['runtime_sha256'],
                        runtime_sha256=replacement['runtime_sha256']))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--previous-python', type=Path, required=True)
    parser.add_argument('--previous-source', type=Path, required=True)
    parser.add_argument('--replacement-source', type=Path, default=SOURCE_ROOT)
    parser.add_argument('--transition', type=Path, required=True)
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args()
    print(json.dumps(migrate(args.state_root, args.previous_python,
        json.loads(args.transition.read_text()), previous_source=args.previous_source,
        replacement_source=args.replacement_source, check_only=args.check_only), sort_keys=True))


if __name__ == '__main__':
    main()
