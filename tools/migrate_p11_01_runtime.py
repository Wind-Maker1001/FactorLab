"""Admit the qualified P11-01 executor transition for unchanged Alpaca packages."""
import argparse
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

from factorlab.integrations.alpaca.cloud_runtime import owner_lock, private_root
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.runtime_migration import (_AUDITED, _PROBE, _events,
    require_compatible, require_drained)
from factorlab.trading.storage import decode


PACKAGES = {
    'V69_CAUSAL': 'd5271af9f9af861310efef862e1d5315137e2715a9cc7202565d81812f0eb3c5',
    'P10-12-V179': 'a61f6938cdb1225302e072424e23ce271b0d54aa7ba70a32442f4d046da86a6d',
    'P10-12-V182': '125dcb6414ad6b2e5e9d3e6eb0dfb3af17b3e1655b01b6ba0a9f464e6371d2c1',
}
COMPUTE_CHANGES = frozenset({
    'factorlab.integrations.alpaca.adapter', 'factorlab.integrations.alpaca.models',
    'factorlab.integrations.alpaca.storage', 'factorlab.strategies.loader',
    'factorlab.strategies.package', 'factorlab.strategies.protocol',
    'factorlab.trading.contracts',
})
TRANSITION_FILE = Path(__file__).parent / 'migration' / 'p11_01_transition.json'
REVIEW_FIX_TRANSITION_FILE = Path(__file__).parent / 'migration' / 'p11_01_review_fix_transition.json'
RUNTIME_STABILITY_TRANSITION_FILE = Path(__file__).parent / 'migration' / 'p11_04_transition.json'
SHORT_FILL_TRANSITION_FILE = Path(__file__).parent / 'migration' / 'p16_01_short_fill_transition.json'
FINANCING_TRANSITION_FILE = Path(__file__).parent / 'migration' / 'p16_01_financing_transition.json'
RUNTIME_STABILITY_COMPUTE = frozenset({
    'factorlab.cross_market.calendar',
    'factorlab.integrations.alpaca.market_data.inputs',
    'factorlab.strategies.loader',
    'factorlab.strategies.worker',
    'factorlab._filesystem',
})
RUNTIME_STABILITY_HOST = frozenset({
    'factorlab.integrations.binance_futures_trading.demo_cloud_monitor',
    'factorlab.integrations.binance_futures_trading.demo_cloud_runtime',
})
REVIEW_FIX_PACKAGES = dict(PACKAGES, **{
    'P11-01-LONG-SHORT': '0876e9c2cc3eb6bf5d54f656c6e4cd8b26102a828ad29340fc7fc1e0e54ef782',
})


def probe(python, package):
    script = _PROBE + '\nprint(json.dumps(sorted(visited)))\n'
    output = subprocess.check_output([str(python), '-I', '-c', script, str(package),
        json.dumps(_AUDITED), 'default'], text=True, timeout=300)
    result, closure = output.splitlines()
    return decode(json.loads(result)), set(json.loads(closure))


def qualify(previous, replacement, manifest, previous_closure, replacement_closure, transition,
            *, review_fixes=False, runtime_stability=False, short_fill_recovery=False,
            financing_recovery=False):
    """Bind reviewed endpoints; leave every unlisted identity under the normal gate."""
    package_id = manifest['package_id']
    packages = REVIEW_FIX_PACKAGES if review_fixes or runtime_stability or short_fill_recovery or financing_recovery else PACKAGES
    compute_changes = (RUNTIME_STABILITY_COMPUTE if runtime_stability else
                       frozenset() if review_fixes or short_fill_recovery or financing_recovery else COMPUTE_CHANGES)
    if package_id not in packages.values() or manifest.get('validation_scope') == 'DEMO_ONLY':
        raise ValueError('unchanged qualified Alpaca package required')
    pairs = transition['source_pairs']
    closure = previous_closure | replacement_closure
    if short_fill_recovery or financing_recovery:
        source = ('factorlab.integrations.alpaca.financing' if financing_recovery
                  else 'factorlab.integrations.alpaca.portfolio')
        if (previous_closure != replacement_closure
                or set(pairs) != {source}
                or set(pairs) & closure):
            raise ValueError('unsupported recovery closure transition')
    elif runtime_stability:
        if (previous_closure - replacement_closure
                or replacement_closure - previous_closure - {'factorlab._filesystem'}
                or set(pairs) != compute_changes | RUNTIME_STABILITY_HOST):
            raise ValueError('unsupported compute closure transition')
    elif set(pairs) & closure != compute_changes:
        raise ValueError('unsupported compute closure transition')
    normalized = deepcopy(replacement)
    for name, pair in pairs.items():
        if (previous['sources'].get(name) != pair['previous']
                or replacement['sources'].get(name) != pair['replacement']):
            raise ValueError('unsupported exact source pair: ' + name)
        if pair['previous'] is None:
            normalized['sources'].pop(name, None)
        else:
            normalized['sources'][name] = pair['previous']
    require_compatible(previous, normalized, manifest)
    return dict(kind=('P16_01_FINANCING_RECOVERY' if financing_recovery
                      else 'P16_01_SHORT_FILL_RECOVERY' if short_fill_recovery
                      else 'P11_04_RUNTIME_STABILITY_TRANSITION' if runtime_stability
                      else 'P11_01_REVIEW_FIX_TRANSITION' if review_fixes
                      else 'P11_01_QUALIFIED_EXECUTOR_TRANSITION'),
        qualification=transition['qualification'], source_pairs=pairs)


def migrate(root, previous_python, *, review_fixes=False, runtime_stability=False,
            short_fill_recovery=False, financing_recovery=False):
    root = private_root(root)
    transition_file = (FINANCING_TRANSITION_FILE if financing_recovery else
                       SHORT_FILL_TRANSITION_FILE if short_fill_recovery else
                       RUNTIME_STABILITY_TRANSITION_FILE if runtime_stability else
                       REVIEW_FIX_TRANSITION_FILE if review_fixes else TRANSITION_FILE)
    transition = json.loads(transition_file.read_text())
    packages = REVIEW_FIX_PACKAGES if review_fixes or runtime_stability or short_fill_recovery or financing_recovery else PACKAGES
    with owner_lock(root), closing(DeploymentStore(root / 'deployments.sqlite3')) as registry:
        # No admission is written until every active original instance is verified.
        prepared = []
        active = dict(registry.db.execute(
            'SELECT instance_id,active FROM instance_deployment WHERE active IS NOT NULL'))
        allowed_populations = ((PACKAGES, REVIEW_FIX_PACKAGES)
                               if runtime_stability or short_fill_recovery or financing_recovery else (packages,))
        if active not in allowed_populations:
            raise ValueError('exact qualified active package population required')
        with closing(sqlite3.connect(
                (root / 'portfolio.sqlite3').as_uri() + '?mode=ro', uri=True)) as portfolio:
            if portfolio.execute("SELECT 1 FROM sqlite_master WHERE name='dr_replay_identity'").fetchone():
                raise ValueError('restored ledger requires its writer-backed recovery path')
            for payload, in portfolio.execute('SELECT payload FROM portfolio_risk_config'):
                config = decode(json.loads(payload))
                if set(config['limits'].get('equity_margin', {})) & PACKAGES.keys():
                    raise ValueError('original instances must retain cash-only authorization')
        try:
            for owner, package_id in sorted(active.items()):
                view = registry.for_instance(owner)
                prepared.append((view, package_id, None, None, None))
                if view.pending() is not None or view.activation_callback() is not None:
                    raise ValueError('runtime upgrade requires stable instance ' + owner)
                require_drained(view, package_id, _events(root, 'alpaca', view, package_id))
                manifest = view.manifest(package_id)
                package = root / 'strategy-releases' / package_id
                previous, old_closure = probe(previous_python, package)
                replacement, new_closure = probe(sys.executable, package)
                receipt = qualify(previous, replacement, manifest, old_closure, new_closure, transition,
                                  review_fixes=review_fixes, runtime_stability=runtime_stability,
                                  short_fill_recovery=short_fill_recovery,
                                  financing_recovery=financing_recovery)
                prepared[-1] = (view, package_id, previous['binding'], replacement['binding'], receipt)
            results = []
            for view, package_id, previous, replacement, receipt in prepared:
                created = view.admit_runtime_upgrade(package_id, previous, replacement)
                results.append(dict(instance_id=view.instance_id, package_id=package_id,
                    previous_runtime_sha256=previous['runtime_sha256'],
                    runtime_sha256=replacement['runtime_sha256'], admission_created=created,
                    qualification=receipt))
            return results
        finally:
            for view, *_ in prepared:
                view.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', required=True, type=Path)
    parser.add_argument('--previous-python', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--review-fixes', action='store_true')
    mode.add_argument('--runtime-stability', action='store_true')
    mode.add_argument('--short-fill-recovery', action='store_true')
    mode.add_argument('--financing-recovery', action='store_true')
    args = parser.parse_args()
    print(json.dumps(migrate(args.state_root, args.previous_python,
                             review_fixes=args.review_fixes,
                             runtime_stability=args.runtime_stability,
                             short_fill_recovery=args.short_fill_recovery,
                             financing_recovery=args.financing_recovery), indent=2))
