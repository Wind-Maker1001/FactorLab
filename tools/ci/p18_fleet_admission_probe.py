"""Exercise exact four-package admission against disposable offline SQLite state."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import shutil
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, required=True)
    parser.add_argument('--previous-source', type=Path, required=True)
    parser.add_argument('--candidate-source', type=Path, required=True)
    parser.add_argument('--proof', type=Path, action='append', required=True)
    parser.add_argument('--packages', type=Path, action='append', required=True)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.repository / 'src'), str(args.repository)]
    from factorlab.strategies.deployment import DeploymentStore
    from factorlab.strategies.package import read_package
    from factorlab.trading.storage import decode, dumps
    from tools import migrate_p16_04_runtime as operator
    proofs = {}
    for path in args.proof:
        value = decode(json.loads(path.read_text()))
        for proof in value if isinstance(value, list) else [value]:
            proofs[proof['previous']['manifest']['package_id']] = proof
    args.workspace.mkdir(mode=0o700)
    releases = args.workspace / 'strategy-releases'
    releases.mkdir()
    database = args.workspace / 'strategy-deployment.sqlite3'
    with closing(DeploymentStore(database)) as registry:
        for owner, package_id in operator.HOST_FLEET_PACKAGES.items():
            package = next(root / package_id for root in args.packages if (root / package_id).is_dir())
            installed = releases / package_id
            shutil.copytree(package, installed)
            manifest, _ = read_package(installed)
            registry.register_package(manifest)
            registry.register_instance(dict(instance_id=owner, allocation_id=owner,
                account_id=manifest['account_id'], market=manifest['market'], strategy_id=manifest['strategy_id']))
            registry.db.execute('UPDATE instance_deployment SET active=?,stable=?,checkpoint=?,watermark=? WHERE instance_id=?',
                (package_id, package_id, '{"financial_fact":"preserved"}', 'committed-event', owner))
            registry.db.execute('INSERT INTO instance_runtime_bindings VALUES(?,?,?)',
                (owner, package_id, dumps(proofs[package_id]['previous']['binding'])))
        registry.db.commit()
        original_bindings = list(registry.db.execute('SELECT * FROM instance_runtime_bindings'))
        original_state = list(registry.db.execute('SELECT * FROM instance_deployment'))
    operator.SOURCE_ROOT = args.candidate_source
    original_admit = DeploymentStore.admit_runtime_upgrade
    written = []

    def late_failure(store, *values):
        if store.instance_id == sorted(operator.HOST_FLEET_PACKAGES)[-1]:
            assert written
            raise ValueError('injected late fleet admission failure')
        result = original_admit(store, *values)
        written.append(store.instance_id)
        return result

    DeploymentStore.admit_runtime_upgrade = late_failure
    try:
        try:
            operator.migrate(args.workspace, sys.executable,
                previous_source=args.previous_source, stage='host-fleet')
        except ValueError as error:
            if str(error) != 'injected late fleet admission failure':
                raise
        else:
            raise AssertionError('late failure was not exercised')
    finally:
        DeploymentStore.admit_runtime_upgrade = original_admit
    with closing(DeploymentStore(database)) as registry:
        assert registry.db.execute('SELECT COUNT(*) FROM instance_runtime_admissions').fetchone()[0] == 0
        assert list(registry.db.execute('SELECT * FROM instance_runtime_bindings')) == original_bindings
        assert list(registry.db.execute('SELECT * FROM instance_deployment')) == original_state
    admitted = operator.migrate(args.workspace, sys.executable,
        previous_source=args.previous_source, stage='host-fleet')
    assert len(admitted) == 4 and all(row['admission_created'] for row in admitted)
    replay = operator.migrate(args.workspace, sys.executable,
        previous_source=args.previous_source, stage='host-fleet')
    assert len(replay) == 4 and not any(row['admission_created'] for row in replay)
    with closing(DeploymentStore(database)) as registry:
        assert registry.db.execute('SELECT COUNT(*) FROM instance_runtime_admissions').fetchone()[0] == 4
        assert list(registry.db.execute('SELECT * FROM instance_runtime_bindings')) == original_bindings
        assert list(registry.db.execute('SELECT * FROM instance_deployment')) == original_state
    result = dict(package_ids=sorted(operator.HOST_FLEET_PACKAGES.values()),
        earlier_writes_before_failure=written, late_failure_rolled_back=True,
        bindings_checkpoint_watermark_preserved=True, admitted=admitted,
        replay_created_no_admissions=True, production_state_used=False)
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
