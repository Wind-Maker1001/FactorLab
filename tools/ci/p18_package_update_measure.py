"""Measure one real offline V2 package activation in a 1/4/16-instance registry."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sys
from time import perf_counter


def measure(root, count):
    from factorlab.strategies.deployment import DeploymentController, DeploymentStore, OfflineAdapter
    from factorlab.strategies.loader import LoadedStrategy
    from factorlab.strategies.package import build_package, install_package
    from factorlab.trading.storage import dumps
    from tools.measure_runtime_migration import package, usage

    root.mkdir()
    database = root / 'strategy-deployment.sqlite3'
    with closing(DeploymentStore(database)) as registry:
        for index in range(count):
            installed, manifest = package(root, index)
            with closing(LoadedStrategy.from_strategy_package(installed, trusted=True)) as strategy:
                runtime_binding = strategy.binding
            owner = 'measurement-' + str(index)
            registry.register_instance(dict(market='BINANCE_USDM', account_id='offline-' + str(index),
                instance_id=owner, allocation_id='allocation-' + str(index), strategy_id='measurement'))
            registry.register_package(manifest)
            registry.db.execute('UPDATE instance_deployment SET active=?,stable=? WHERE instance_id=?',
                (manifest['package_id'], manifest['package_id'], owner))
            registry.db.execute('INSERT INTO instance_runtime_bindings VALUES(?,?,?)',
                (owner, manifest['package_id'], dumps(runtime_binding)))
            if index == 0:
                original = manifest
        registry.db.commit()
        untouched = {row[0]: row[1] for row in registry.db.execute(
            'SELECT instance_id,active FROM instance_deployment WHERE instance_id != ?', ('measurement-0',))}
        before = usage()
        started = perf_counter()
        source = root / 'source-0'
        path = source / 'strategy.py'
        path.write_text(path.read_text().replace("Decimal('.9')", "Decimal('.8')"))
        updated = {key: value for key, value in original.items() if key != 'package_id'}
        updated['files'] = {'strategy.py': ''}
        updated['code_commit'] = 'b' * 40
        archive = root / 'local-update.zip'
        new = build_package(source, updated, archive)
        installed, _ = install_package(archive, root / 'strategy-releases')
        built = perf_counter()
        with closing(registry.for_instance('measurement-0')) as view:
            view.request(new, dict(schema='FACTORLAB_CHAMPION_PROMOTION_V2', binding=view.binding(),
                selection_id='offline-local-update', decision='PROMOTE', qualified=True, strictly_better=True,
                expected_active=original['package_id'], package_id=new['package_id'], evidence=new['evidence']))
            with closing(LoadedStrategy.from_strategy_package(installed, trusted=True)) as strategy:
                loaded = perf_counter()
                controller = DeploymentController(view, OfflineAdapter(), load_strategy=lambda _: strategy)
                result = controller.step()
                assert result['active'] == new['package_id']
                assert view.pending() is None
        finished = perf_counter()
        assert untouched == {row[0]: row[1] for row in registry.db.execute(
            'SELECT instance_id,active FROM instance_deployment WHERE instance_id != ?', ('measurement-0',))}
        after = usage()
        for scope in after:
            for key in ('user_s', 'system_s', 'in_blocks', 'out_blocks'):
                after[scope][key] -= before[scope][key]
        return dict(instances=count, updated_instances=1, candidate_workers_loaded=1,
            package_build_install_s=built-started, worker_load_request_s=loaded-built,
            activation_s=finished-loaded, total_s=finished-started, usage=after,
            untouched_instance_bindings_preserved=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--repository', type=Path, required=True)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.source_root), str(args.repository)]
    args.workspace.mkdir()
    results = [measure(args.workspace / str(count), count) for count in (1, 4, 16)]
    args.output.write_text(json.dumps(results, indent=2) + '\n')
    print(json.dumps(results))


if __name__ == '__main__':
    main()
