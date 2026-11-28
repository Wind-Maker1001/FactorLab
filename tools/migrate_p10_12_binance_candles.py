"""Qualify exact Demo input repairs under the existing owner lock."""
import argparse
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sys

from factorlab.integrations.binance_futures_trading.demo_runtime import operator_lock
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.runtime_migration import _events, require_compatible, require_drained
from factorlab.strategies.runtime_migration import _AUDITED, _PROBE
from factorlab.trading.storage import decode
import json
import subprocess


def policy_probe(python, package, *, demo_validation):
    script = _PROBE + '\nprint(json.dumps(sorted(visited)))\n'
    output = subprocess.check_output([str(python), '-I', '-c', script, str(package),
        json.dumps(_AUDITED), 'demo' if demo_validation else 'default'], text=True, timeout=300)
    result, closure = output.splitlines()
    return decode(json.loads(result)), set(json.loads(closure))


SOURCE = 'factorlab.integrations.binance_futures_trading.demo_market_collection'
PAIR = ('7414e3b46582bad86ad50099ed4dd3c9c90e677bd942a3ab6f5da2a3cefa4d8e',
        '122649ddd5636058a6f0cc1a5d9330f542601baa99dc32ce1a7466c18278daec')


FUNDING_PAIRS = {
    'factorlab.integrations.binance_futures_trading.demo_instance_host': (
        'f495bab05713a070ac28703ef14ab323d55c33f8ffe5fac02437c9da44505493',
        '3d66c68a778f04df99ad21a601213d0dc6182c027bf167f3f430ffe081fdbfb3'),
    'factorlab.integrations.binance_futures_trading.demo_portfolio_adapter': (
        'bf890372851aa99ae9a6f7cf177de863a800cb9fa47bd54fe0c46a6a4f065464',
        'ff434f84b46235549678406caae13ce8952c2aabc7fca5cdd7d1912e75cb22a4'),
}


QUOTE_PAIR = (PAIR[1], '5593ac44c2236c16929204ae71ef0dac9fe3286cd99c4c1e4afc054fee065a97')


MARGIN_PAIRS = {
    'factorlab.integrations.binance_futures_trading.demo_instance_capability': (
        '5d889216769576bc9b951d70f6e1e7c4d1a92eb04e05c0eb9de9043aa57b8950',
        '87135108cffda861e3404f00e8d6ad673ec38cfe592ec01dee76fd7c945c6ea2'),
}


def qualify(previous, replacement, manifest, old_closure, new_closure, *, fresh_funding=False,
            quote_clock=False, account_margin=False):
    if manifest.get('validation_scope') != 'DEMO_ONLY':
        raise ValueError('Demo-only package required')
    if sum((fresh_funding, quote_clock, account_margin)) > 1:
        raise ValueError('select one exact repair')
    pairs = (MARGIN_PAIRS if account_margin else FUNDING_PAIRS if fresh_funding
             else {SOURCE: QUOTE_PAIR if quote_clock else PAIR})
    if set(pairs) & (old_closure | new_closure):
        raise ValueError('Demo repair changes strategy compute closure')
    if any((previous['sources'].get(name), replacement['sources'].get(name)) != pair
           for name, pair in pairs.items()):
        raise ValueError('unsupported Demo source pair')
    normalized = deepcopy(replacement)
    for name, pair in pairs.items():
        normalized['sources'][name] = pair[0]
    require_compatible(previous, normalized, manifest)


def migrate(root, previous_python, *, fresh_funding=False, quote_clock=False, account_margin=False):
    root = Path(root).resolve(strict=True)
    with operator_lock(root), closing(DeploymentStore(root / 'strategy-deployment.sqlite3')) as registry:
        prepared = []
        for row in registry.instances():
            if row['binding'] is None:
                continue
            with closing(registry.for_instance(row['instance_id'])) as view:
                package_id = view.snapshot()['active']
                if package_id is None:
                    continue
                if view.pending() is not None or view.activation_callback() is not None:
                    raise ValueError('stable instance required')
                require_drained(view, package_id, _events(root, 'binance', view, package_id))
                manifest = view.manifest(package_id)
                package = root / 'strategy-releases' / package_id
                previous, old_closure = policy_probe(previous_python, package, demo_validation=True)
                replacement, new_closure = policy_probe(sys.executable, package, demo_validation=True)
                qualify(previous, replacement, manifest, old_closure, new_closure,
                    fresh_funding=fresh_funding, quote_clock=quote_clock, account_margin=account_margin)
                prepared.append((row['instance_id'], package_id, previous['binding'], replacement['binding']))
        result = []
        for owner, package_id, previous, replacement in prepared:
            with closing(registry.for_instance(owner)) as view:
                created = view.admit_runtime_upgrade(package_id, previous, replacement)
                result.append(dict(instance_id=owner, package_id=package_id, admission_created=created,
                    qualification=('EXACT_DEMO_ACCOUNT_MARGIN_SCOPE' if account_margin
                                   else 'EXACT_DEMO_FRESH_FUNDING_BASELINE' if fresh_funding
                                   else 'EXACT_DEMO_QUOTE_CLOCK_RECALIBRATION' if quote_clock
                                   else 'EXACT_DEMO_CANDLE_INTEGER_PARAMETERS')))
        return result


if __name__ == '__main__':
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', required=True, type=Path)
    parser.add_argument('--previous-python', required=True, type=Path)
    repairs = parser.add_mutually_exclusive_group()
    repairs.add_argument('--fresh-funding-baseline', action='store_true')
    repairs.add_argument('--quote-clock-recalibration', action='store_true')
    repairs.add_argument('--account-margin-scope', action='store_true')
    args = parser.parse_args()
    print(json.dumps(migrate(args.state_root, args.previous_python,
        fresh_funding=args.fresh_funding_baseline, quote_clock=args.quote_clock_recalibration,
        account_margin=args.account_margin_scope),
        sort_keys=True))
