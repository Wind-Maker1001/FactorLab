"""Admit the exact Funding Carry source addition for existing Demo packages."""
import argparse
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sys

from factorlab.integrations.binance_futures_trading.demo_runtime import operator_lock
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.loader import SOURCE_ROOT
from factorlab.strategies.runtime_migration import _events, require_compatible, require_drained
from tools.migrate_p16_01_binance_recovery import policy_probe

PACKAGES = {
    'p10-12-binance-one-reset-20261128': '472fa7508a957e10bc3dd98e065a4c5904732af6d0a8a96f38eeec4fb3c3dfb0',
    'p10-12-binance-two-reset-20261128': '9f2b272ef0cf96a2da7aafddf95a857b7bfbfabf6830c0e27c22b4011c679c2d',
    'p16-02-short-validation': '44268d884f53732c67bb8f5999970b1ca3cc7129d90c6e7bbe612ee1d2bf54d2',
}
SOURCE_PAIRS = {
    'factorlab.factors.preprocess': ('27ec34e423910d7f1cd407cbca05382ddac97ddd33cefa3959183c6038bcc3b5',
                                   'c18cc9c99d9509f96a5ae14981d8a345be92f36c2f25e2d67542c7442a4b279f'),
    'factorlab.strategies.funding_carry_runtime': (None, 'c72a96af870f2799a7ca5cd29c3e89d603fda99ff4be84e613346980be447913'),
    'factorlab.compute.operators': (None, '2dd80c5b18bf37645a937289652c5f8d944da8010f0021f8917a4ba544178d87'),
    'factorlab.portfolio.construction': (None, 'c9cecfdf6d4cb25ca974c439ca5f467f619622c33ddeeb8b28e7eaea994dc550'),
    'factorlab.factors.market': (None, 'a3c7ca7f4c3a268cc825a2a6811f547008f570c9bc298aee285daf67a7b684e0'),
    'factorlab.strategies.research_handoff': (None, 'a0a21e10b2c9d51964f960b4d40a428e29b51b66319e58b679a7a4bf9c131467'),
}


WARMUP_SOURCE_PAIRS = {
    'factorlab.integrations.binance_futures_trading.demo_history_warmup':
        (None, '638217651b18778298efddb00ca1904c833681afb1ce81f69a781133dd90556e'),
    'factorlab.integrations.binance_futures_trading.market_admission':
        (None, 'd217a651aaa0274ae2d854fed3d554e7b815e81c97dfdc04a50cef1e9eee9a91'),
    'factorlab.integrations.binance_futures_trading.demo_market_collection':
        ('84320ebad7b565a1d2862383e5685b84ec8487b5977e8b7f712bdb5f834ddfcf',
         '45e4d471874774d5b2d93f2275f7d1af350b505cea61a01c28e267072e86775a'),
    'factorlab.trading.strategy':
        ('bf03d2eb206ced629f8557f8dbe7f948673f36fbd07930a6559556194a5a794c',
         'f154bc90d1b7774eb17c085c50dd1676e43d963082c6c9092b3611fc46deb62c'),
    'factorlab.strategies.events':
        ('1a5dfdf650909ae79c9c74021f3b8cf867be46df0f37dbadc1a739f799fe7b2b',
         'e3c53591e7b44a22b4fe4782b5496482e062190547797cbddf0be0e31aaafabf'),
    'factorlab.integrations.binance_futures_trading.demo_grid_supervisor':
        ('81cfa0eca445e2a0a31d98dc90f5055eeb6dcfbb1b4c9857c9754aa9a8c4d1df',
         '918fdfd041eba55cdd43255a75a799d0c254958d8acd768daf7103d70c1b65de'),
    'factorlab.integrations.binance_futures_trading.demo_market_feed':
        ('df8a0f0434c80f2e4742d73bf87d34ce15acf1c8d2861ff9294d10242635fdde',
         '2a49bf6cc6ee998108ee069018b16a63f64324f2b6ba9208bcdc694c882d1d40'),
    'factorlab.integrations.binance_futures_trading.demo_instance_host':
        ('b3b049ca82fd11660d64913c5973282424812231e82f524b672260c02d79b4c6',
         'edeae4c093e7f2914fa72bfbfb535d7c906e303df4083ef29636d0e4aed05720'),
    'factorlab.integrations.binance_futures_trading.observability':
        ('803cf4bba2642884dc5c3056afa85ef018261e8233ae7c34218b415dd79feeaa',
         '7f35219ce509f7f0c4a7f26d011e0b11b7961293951e01a52e731df9e2170641'),
    'factorlab.integrations.binance_futures_trading.demo_strategy_context':
        ('843648ddd4bcaf12e18c6561fed8b61b9e6cc835eceab6c8e600234e2a1148ae',
         '3ebffc5d23d0e0f1eac23f27dc85d5d431c8de4030f6caaf20b159ccd234a9b8'),
    'factorlab.strategies.decision_runtime':
        ('74cb2848f015a1e606e9ab76d1c30d4e3d8f2c7c9d9666b6216325240c487d68',
         '508a772f0932049af22c726d8a5246652914ba3ed644bae8caaa4bd931fd54f0'),
}


def qualify(previous, replacement, manifest, old_closure, new_closure, *, stage='consumer'):
    if manifest['package_id'] not in PACKAGES.values() or old_closure != new_closure:
        raise ValueError('original package and unchanged compute closure required')
    pairs = {'consumer': SOURCE_PAIRS, 'warmup': WARMUP_SOURCE_PAIRS}[stage]
    # Existing-module changes are exact reviewed pairs. New modules cannot enter
    # the old strategy's computation through either deployment stage.
    if {name for name, pair in pairs.items() if pair[0] is None} & old_closure:
        raise ValueError('new Funding Carry modules must remain outside existing compute closures')
    changed = {name for name in previous['sources'].keys() | replacement['sources'].keys()
               if previous['sources'].get(name) != replacement['sources'].get(name)}
    if changed != set(pairs):
        raise ValueError('exact Funding Carry source population required')
    normalized = deepcopy(replacement)
    for name, pair in pairs.items():
        if (previous['sources'].get(name), replacement['sources'].get(name)) != pair:
            raise ValueError('unsupported Funding Carry source pair: ' + name)
        if pair[0] is None:
            del normalized['sources'][name]
        else:
            normalized['sources'][name] = pair[0]
    require_compatible(previous, normalized, manifest)


def migrate(root, previous_python, *, previous_source, check_only=False, stage='consumer'):
    root = Path(root).resolve(strict=True)
    with operator_lock(root), closing(DeploymentStore(root / 'strategy-deployment.sqlite3')) as registry:
        active = dict(registry.db.execute('SELECT instance_id,active FROM instance_deployment WHERE active IS NOT NULL'))
        if active != PACKAGES:
            raise ValueError('exact original active package population required')
        prepared = []
        for owner, package_id in sorted(active.items()):
            with closing(registry.for_instance(owner)) as view:
                if view.pending() is not None or view.activation_callback() is not None or view.outstanding(package_id):
                    raise ValueError('stable fully acknowledged instance required: ' + owner)
                require_drained(view, package_id, _events(root, 'binance', view, package_id))
                manifest = view.manifest(package_id)
                options = dict(demo_validation=manifest.get('validation_scope') == 'DEMO_ONLY')
                previous, old_closure = policy_probe(previous_python, root / 'strategy-releases' / package_id,
                    source_root=previous_source, **options)
                replacement, new_closure = policy_probe(sys.executable, root / 'strategy-releases' / package_id,
                    source_root=SOURCE_ROOT, **options)
                qualify(previous, replacement, manifest, old_closure, new_closure, stage=stage)
                view._require_runtime_binding(package_id, previous['binding'], view._runtime_binding(package_id))
                prepared.append((owner, package_id, previous['binding'], replacement['binding']))
        result = []
        for owner, package_id, previous, replacement in prepared:
            with closing(registry.for_instance(owner)) as view:
                created = False if check_only else view.admit_runtime_upgrade(package_id, previous, replacement)
                result.append(dict(instance_id=owner, package_id=package_id, check_only=check_only,
                    admission_created=created, previous_runtime_sha256=previous['runtime_sha256'],
                    runtime_sha256=replacement['runtime_sha256']))
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--previous-python', type=Path, required=True)
    parser.add_argument('--previous-source', type=Path, required=True)
    parser.add_argument('--check-only', action='store_true')
    parser.add_argument('--stage', choices=('consumer', 'warmup'), default='consumer')
    args = parser.parse_args()
    print(json.dumps(migrate(args.state_root, args.previous_python,
        previous_source=args.previous_source, check_only=args.check_only, stage=args.stage), sort_keys=True))
