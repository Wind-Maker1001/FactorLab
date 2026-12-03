"""Admit the exact Funding Carry source addition for existing Demo packages."""
import argparse
import ast
from contextlib import closing
from copy import copy, deepcopy
import json
from pathlib import Path
import sys
import subprocess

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


BOUNDARY_PACKAGES = dict(PACKAGES, **{
    'p16-04-funding-carry': '819be2118fc6ab5b6a6adc8bf9ebfdd0c17b2a801da6a5a1ddca1804750c8097',
})
BOUNDARY_SOURCE_PAIRS = {
    'factorlab.integrations.binance_futures_trading.demo_instance_host':
        ('edeae4c093e7f2914fa72bfbfb535d7c906e303df4083ef29636d0e4aed05720',
         '15445267c63af23963fdfc5176029ee7efd37fcbf9053d4c2e38a04cb97a1043'),
    'factorlab.integrations.binance_futures_trading.demo_instance_owner':
        ('3729bb39cd850b9605a12e97095c904d71e33ab2d8e0275c5d19d18d979083af',
         '03282f24a83458b4ccd7f011e57a6c3379f6f370673ba8d23f972e69395f3ff8'),
    'factorlab.integrations.binance_futures_trading.demo_market_collection':
        ('45e4d471874774d5b2d93f2275f7d1af350b505cea61a01c28e267072e86775a',
         'baddc2853ee007becfbc7cf7134e606dab094b32644d7693461268bf1a8812bd'),
    'factorlab.integrations.binance_futures_trading.demo_market_feed':
        ('2a49bf6cc6ee998108ee069018b16a63f64324f2b6ba9208bcdc694c882d1d40',
         'c43ad4c3f034a170f7b01c84dca808107855a72942329b9964c379b4e6440725'),
    'factorlab.integrations.binance_futures_trading.demo_strategy_release':
        ('f381aff388f86ce9937e746e9c13725cf695be0ca0429847fc23db4c8c475313',
         'ec2d807659154b73447952af7190353174fdec5b813eb143b72487c4ece81b26'),
    'factorlab.strategies.decision_runtime':
        ('508a772f0932049af22c726d8a5246652914ba3ed644bae8caaa4bd931fd54f0',
         '8c0f11569c788bd1e7c2494c826a09b5367ced172beed5873c7f8b0199b0037e'),
    'factorlab.strategies.package':
        ('bea5d96e65d84c178c33b844b055485c4702ef673d19a121f78d82040d8d2851',
         '8077bbee0361c91e2345d2ff093dcd578fcdd04674d3914382e8818010057446'),
}


SCHEDULING_SOURCE_PAIRS = {
    'factorlab.integrations.binance_futures_trading.demo_history_warmup':
        ('638217651b18778298efddb00ca1904c833681afb1ce81f69a781133dd90556e',
         '7b4d1719aea93e04e933296dcd398f78a88b4bc36fb1ad9178ef5543b79807e1'),
}


TURNOVER_SOURCE_PAIRS = {
    'factorlab.strategies.deployment': (
        'cb5f1c75f093c1f3141d6d341a05dbd64d83b40c2ee6a7c21cf192deb366ab03',
        '43ed42e1b085995c2712239956ae496805c04b9aa5b1ba1a1343dcfb121584ac'),
    'factorlab.strategies.funding_carry_runtime': (
        'c72a96af870f2799a7ca5cd29c3e89d603fda99ff4be84e613346980be447913',
        '66c6de1a3c1da62a4b1664b5d8c128581156bd3c83b3ac0512b5fc62350eeb08'),
    'factorlab.strategies.package_recovery': (
        None, 'e50f83280fee0033cc6cd5076fd5b56202e79c8f1b987f9bc60b768a7d40bd66'),
    'factorlab.strategies.protocol': (
        '0ad00f43713ab8f9ece6f10fb855f8f50e10025673b9d5fd8c44498802a3a2b8',
        'd78c3f2dd71e30960b06c754112dcb2bc80e3abd50f76e3a41a6582e1d936dd3'),
    'factorlab.integrations.binance_futures_trading.demo_history_warmup': (
        '7b4d1719aea93e04e933296dcd398f78a88b4bc36fb1ad9178ef5543b79807e1',
        '5901a56f87f223777cdcc050dd386e5f32c7c61b75805c7222899620cc1abf8d'),
    'factorlab.integrations.binance_futures_trading.demo_instance_host': (
        '15445267c63af23963fdfc5176029ee7efd37fcbf9053d4c2e38a04cb97a1043',
        'f6d52e461ef918cd22af244bdaf8f1470b8b7f28eefe42651cbdf24cdfb22b63'),
}


ASYNC_PACKAGES = dict(PACKAGES, **{
    'p16-04-funding-carry': '1c3f1328a1aff8b16ba3f070f3eff7b1cc5ca2a4496eb01d9d1c84e12393da74',
})
ASYNC_SOURCE_PAIRS = {
    'factorlab.integrations.binance_futures_trading.demo_instance_host': (
        'f6d52e461ef918cd22af244bdaf8f1470b8b7f28eefe42651cbdf24cdfb22b63',
        'f7b324440b415a4c6e89b132ca684361fbe90322c0524bd09a45124dceb6428a'),
    'factorlab.integrations.binance_futures_trading.demo_market_collection': (
        'baddc2853ee007becfbc7cf7134e606dab094b32644d7693461268bf1a8812bd',
        '0aba09097d97c1a1aec57952e4e51aff24267ccb5ac0cd6fe1d0c08ca7d2b42b'),
}


NULLABLE_PACKAGE = '8e0d5f755d8c6698e7869c9f510756a40af21d777efcbbb1d27a965e8bb011e1'
NULLABLE_SOURCE_PAIRS = {
    'factorlab.strategies.deployment': (
        '43ed42e1b085995c2712239956ae496805c04b9aa5b1ba1a1343dcfb121584ac',
        '0ee150948bf3339370f40878f63324370f92f432baaeb834c18df91f773b7d60'),
    'factorlab.strategies.funding_carry_runtime': (
        '66c6de1a3c1da62a4b1664b5d8c128581156bd3c83b3ac0512b5fc62350eeb08',
        '882c7e3a5f771ad4abf3c6260a78d97324fbcfdab8be551df0cfb6ff0e68092b'),
    'factorlab.strategies.package_recovery': (
        'e50f83280fee0033cc6cd5076fd5b56202e79c8f1b987f9bc60b768a7d40bd66',
        '40f390e8a52dd3ba0c64564520dd9c7ca718d11f01486e71e75bd9fd4b501c55'),
    'factorlab.strategies.protocol': (
        'd78c3f2dd71e30960b06c754112dcb2bc80e3abd50f76e3a41a6582e1d936dd3',
        '1f42d5bb93f6041fb7d7e4e7dd20b69eb635d08bb7134a4c411932bb983ddbbd'),
    'factorlab.integrations.binance_futures_trading.demo_history_warmup': (
        '5901a56f87f223777cdcc050dd386e5f32c7c61b75805c7222899620cc1abf8d',
        'ba0e3a8290ae90e197a552005cfae7e4387f1c256ccd931e8b2bd7cca975f130'),
    'factorlab.integrations.binance_futures_trading.demo_instance_host': (
        'f7b324440b415a4c6e89b132ca684361fbe90322c0524bd09a45124dceb6428a',
        '65a8794151da08259a6cb8cbfab4ada984f666cedddbc549c892e3c927349ed2'),
}


HOST_FLEET_PACKAGES = dict(PACKAGES, **{'p16-04-funding-carry': NULLABLE_PACKAGE})


HOST_RECOVERY_SOURCE_PAIRS = {
    'factorlab.integrations.binance_futures_trading.demo_bar_acquisition':
        (None, '038f661fe9ff9a39356bd253bf13b2c95d135e5c9ff8cdfe53253c0340c1115a'),
    'factorlab.integrations.binance_futures_trading.demo_history_warmup':
        ('ba0e3a8290ae90e197a552005cfae7e4387f1c256ccd931e8b2bd7cca975f130',
         '86be795590207e754d916ecba2b37029a43cef299bc068e4620f4ab79171fc5b'),
    'factorlab.integrations.binance_futures_trading.demo_instance_execution':
        ('dd5efbbab786651b13a4b26008073d08faa633f893d2b8de272d375c2278966e',
         '7b74ac23729557ea9e2f8f54f48efe2e5c74e7996ccef110df237950dc98edd5'),
    'factorlab.integrations.binance_futures_trading.demo_instance_host':
        ('65a8794151da08259a6cb8cbfab4ada984f666cedddbc549c892e3c927349ed2',
         '296fcf22edcd9f0ea6f10c394575dc68349b02532d00c4674619aac58446f0f6'),
    'factorlab.integrations.binance_futures_trading.tradfi_cloud':
        ('3d45e249588bdbf4febc6e860aa4ed3ec7058d20eb6d2fa809ca3a2f62b65624',
         '66957a666f77ae53897a739f0eca2dd1a9cc0bad605e535ba48235965ca00e6c'),
}


HOST_LIFECYCLE_SOURCE_PAIRS = {
    'factorlab.integrations.binance_futures_trading.demo_grid_context': (
        '2e8ea2ac00f86dd27594ba50b7a6110a96c7bd3fd9783924170700394373546e',
        '1461acf31c68248007c84c5254c79e75d559982c48f82892b47af51604fd2c07'),
    'factorlab.integrations.binance_futures_trading.demo_instance_host': (
        '296fcf22edcd9f0ea6f10c394575dc68349b02532d00c4674619aac58446f0f6',
        'df93ea774d44bbf0f2a7b62cff4dface103e49334da684c8c75c0fa17ca9d55d'),
}


def qualify(previous, replacement, manifest, old_closure, new_closure, *, stage='consumer'):
    if stage == 'host-recovery':
        from factorlab.strategies.package import validate_manifest
        validate_manifest(manifest)
        if (manifest['package_id'] != NULLABLE_PACKAGE
                or manifest['requirements']['data']['data_types'] != ['closed_bar', 'funding_settlement']
                or manifest['dependencies'] != ['numpy==2.3.4', 'pandas==2.3.3']
                or manifest.get('validation_scope') != 'DEMO_ONLY'
                or HOST_RECOVERY_SOURCE_PAIRS.keys() & (old_closure | new_closure)):
            raise ValueError('exact non-forecast Funding Carry host recovery boundary required')
    if stage in {'host-fleet', 'host-lifecycle'}:
        from factorlab.strategies.package import validate_manifest
        validate_manifest(manifest)
        host_pairs = (HOST_LIFECYCLE_SOURCE_PAIRS if stage == 'host-lifecycle'
                      else HOST_RECOVERY_SOURCE_PAIRS)
        if host_pairs.keys() & (old_closure | new_closure):
            raise ValueError('host changes must remain outside exact package compute closures')
    packages = (HOST_FLEET_PACKAGES if stage in {'host-fleet', 'host-lifecycle'} else
                {'p16-04-funding-carry': NULLABLE_PACKAGE} if stage == 'host-recovery' else
                ASYNC_PACKAGES if stage in {'async', 'nullable'} else
                BOUNDARY_PACKAGES if stage in {'boundary', 'scheduling', 'turnover'} else PACKAGES)
    if manifest['package_id'] not in packages.values() or old_closure != new_closure:
        raise ValueError('original package and unchanged compute closure required')
    pairs = {'consumer': SOURCE_PAIRS, 'warmup': WARMUP_SOURCE_PAIRS,
             'boundary': BOUNDARY_SOURCE_PAIRS, 'scheduling': SCHEDULING_SOURCE_PAIRS,
             'turnover': TURNOVER_SOURCE_PAIRS, 'async': ASYNC_SOURCE_PAIRS,
             'nullable': NULLABLE_SOURCE_PAIRS, 'host-recovery': HOST_RECOVERY_SOURCE_PAIRS,
             'host-fleet': HOST_RECOVERY_SOURCE_PAIRS,
             'host-lifecycle': HOST_LIFECYCLE_SOURCE_PAIRS}[stage]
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


def turnover_recovery_verifier(previous, replacement, manifest, old_closure, new_closure,
                               replacement_binding, *, registered_binding=None, stage='turnover'):
    """Bind combined recovery to an exact executor transition and package binding."""
    qualify(previous, replacement, manifest, old_closure, new_closure, stage=stage)
    baseline = deepcopy(previous['binding'] if registered_binding is None else registered_binding)
    if dict(baseline, runtime_sha256=previous['binding']['runtime_sha256']) != previous['binding']:
        raise ValueError('registered package binding differs from qualified previous runtime')
    candidate = deepcopy(replacement_binding)
    if replacement['binding']['runtime_sha256'] != candidate['runtime_sha256']:
        raise ValueError('replacement package must use the qualified runtime')

    def verify_runtime(original_binding, runtime_binding):
        if original_binding != baseline or runtime_binding != candidate:
            raise ValueError('combined recovery runtime binding changed')

    return verify_runtime


def boundary_probe_script(package_id):
    """Audit the exact frozen wrapper; provenance copies are not executable roots."""
    from factorlab.strategies.runtime_migration import _PROBE

    if package_id not in {BOUNDARY_PACKAGES['p16-04-funding-carry'], ASYNC_PACKAGES['p16-04-funding-carry'], NULLABLE_PACKAGE}:
        raise ValueError('exact frozen Funding Carry package required')
    tree = ast.parse(_PROBE)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == 'framework' for target in node.targets):
            node.value.elts.append(ast.Constant('factorlab_selected_strategy.strategy'))
        if (isinstance(node, ast.For) and isinstance(node.target, ast.Name)
                and node.target.id == 'path' and isinstance(node.iter, ast.Call)
                and isinstance(node.iter.func, ast.Name) and node.iter.func.id == 'sorted'):
            node.body.insert(0, ast.parse(
                "if path.relative_to(package).parts[0] == 'research_sources':\n    continue\n").body[0])
    visit = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'visit')
    for node in ast.walk(visit):
        if (isinstance(node, ast.If) and len(node.body) == 1
                and isinstance(node.body[0], ast.Raise)
                and isinstance(node.body[0].exc, ast.Call)
                and node.body[0].exc.args
                and isinstance(node.body[0].exc.args[0], ast.BinOp)
                and isinstance(node.body[0].exc.args[0].left, ast.Constant)
                and node.body[0].exc.args[0].left.value == 'unresolved runtime import '):
            rejected = node.body
            absence = ast.parse(
                "if name == 'factorlab.research.cross_sectional_data' and target in {\n"
                "    'factorlab.research.data_versions.read_partition',\n"
                "    'factorlab.research.data_versions.DataVersionStore'}:\n"
                "    sources[target] = 'absent:frozen-offline-research-dependency'\n").body[0]
            absence.orelse = rejected
            node.body = [absence]
    verification = ast.parse(
        "if strategy.package_manifest['package_id'] != " + repr(package_id) + ":\n"
        "    raise ValueError('frozen package identity changed')\n")
    position = next(i for i, node in enumerate(tree.body) if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == 'strategy' for target in node.targets))
    tree.body[position + 1:position + 1] = verification.body
    return ast.unparse(ast.fix_missing_locations(tree))


def boundary_policy_probe(python, package, *, demo_validation, source_root):
    from factorlab.strategies.runtime_migration import _AUDITED
    from factorlab.trading.storage import decode

    manifest = json.loads((Path(package) / 'manifest.json').read_text())
    if manifest['package_id'] not in {BOUNDARY_PACKAGES['p16-04-funding-carry'], ASYNC_PACKAGES['p16-04-funding-carry'], NULLABLE_PACKAGE}:
        return policy_probe(python, package, demo_validation=demo_validation, source_root=source_root)
    script = ('import sys\nsys.path.insert(0, ' + repr(str(source_root)) + ')\n'
              + boundary_probe_script(manifest['package_id']) + '\nprint(json.dumps(sorted(visited)))\n')
    output = subprocess.check_output([str(python), '-I', '-B', '-c', script, str(package),
        json.dumps(_AUDITED), 'demo' if demo_validation else 'default'], text=True, timeout=300)
    result, closure = output.splitlines()
    return decode(json.loads(result)), set(json.loads(closure))


def migrate(root, previous_python, *, previous_source, check_only=False, stage='consumer'):
    root = Path(root).resolve(strict=True)
    with (operator_lock(root), closing(DeploymentStore(root / 'strategy-deployment.sqlite3')) as registry,
          registry.atomic()):
        active = dict(registry.db.execute('SELECT instance_id,active FROM instance_deployment WHERE active IS NOT NULL'))
        if active != (HOST_FLEET_PACKAGES if stage in {'host-fleet', 'host-lifecycle'} else
                      ASYNC_PACKAGES if stage == 'async' else
                      BOUNDARY_PACKAGES if stage in {'boundary', 'scheduling'} else PACKAGES):
            raise ValueError('exact original active package population required')
        prepared = []
        for owner, package_id in sorted(active.items()):
            view = copy(registry)
            view.instance_id = owner
            if view.pending() is not None or view.activation_callback() is not None or view.outstanding(package_id):
                raise ValueError('stable fully acknowledged instance required: ' + owner)
            require_drained(view, package_id, _events(root, 'binance', view, package_id))
            manifest = view.manifest(package_id)
            options = dict(demo_validation=manifest.get('validation_scope') == 'DEMO_ONLY')
            probe = boundary_policy_probe if stage in {'boundary', 'scheduling', 'async', 'host-fleet', 'host-lifecycle'} else policy_probe
            previous, old_closure = probe(previous_python, root / 'strategy-releases' / package_id,
                source_root=previous_source, **options)
            replacement, new_closure = probe(sys.executable, root / 'strategy-releases' / package_id,
                source_root=SOURCE_ROOT, **options)
            qualify(previous, replacement, manifest, old_closure, new_closure, stage=stage)
            view._require_runtime_binding(package_id, previous['binding'], view._runtime_binding(package_id))
            prepared.append((owner, package_id, previous['binding'], replacement['binding']))
        result = []
        for owner, package_id, previous, replacement in prepared:
            view = copy(registry)
            view.instance_id = owner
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
    parser.add_argument('--stage', choices=('consumer', 'warmup', 'boundary', 'scheduling', 'async', 'host-fleet', 'host-lifecycle'), default='consumer')
    args = parser.parse_args()
    print(json.dumps(migrate(args.state_root, args.previous_python,
        previous_source=args.previous_source, check_only=args.check_only, stage=args.stage), sort_keys=True))
