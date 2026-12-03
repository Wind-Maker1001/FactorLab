from contextlib import closing, nullcontext
from copy import deepcopy
import json
from pathlib import Path

import pytest

from factorlab.strategies import runtime_migration as migration
from factorlab.strategies.deployment import DeploymentStore
from factorlab.trading.storage import dumps
from test_runtime_admission_atomic import prepared_batch
from test_strategy_management_v2 import binding, package


ENDPOINTS = json.loads((Path(__file__).parents[1] / 'fixtures/p18_alpaca_endpoints.json').read_text())
QUALIFICATION = migration.P18_ALPACA_FINANCIAL_TRANSITION


@pytest.mark.parametrize('defect', [None, 'endpoint', 'closure', 'dependency', 'population'])
def test_preparation_applies_named_qualification(tmp_path, monkeypatch, defect):
    prepared_batch(tmp_path, monkeypatch)
    pairs = {package_id: proofs(package_id) for package_id in ENDPOINTS}
    active = {str(n): dict(package_id=package_id, manifest=pair[0]['manifest'], binding={})
              for n, (package_id, pair) in enumerate(pairs.items())}
    new = next(iter(pairs.values()))[1]
    if defect == 'endpoint':
        new['sources']['factorlab.integrations.alpaca.models'] = 'changed'
    elif defect == 'closure':
        new['compute_closure'].append('unreviewed')
    elif defect == 'dependency':
        new['dependencies']['numpy'] = 'changed'
    elif defect == 'population':
        active.pop('0')
    monkeypatch.setattr(migration, '_active', lambda registry: active)
    monkeypatch.setattr(migration.subprocess, 'check_output', lambda *args, **kwargs:
                        json.dumps([str(tmp_path / 'old-source'), str(tmp_path), str(tmp_path / 'old-python')]))
    def batch(python, *args, **kwargs):
        return dict(immutable=True, packages=[pair[0 if python == 'old' else 1] for pair in pairs.values()],
                    dependencies={'numpy': 'same'}, interpreter={'stdlib': 'same'}, references=[],
                    generation={}, roots=[], environment_roots=[])
    monkeypatch.setattr(migration, 'probe_batch', batch)
    if defect is None:
        result = migration.prepare(tmp_path, 'old', market='alpaca', qualification=QUALIFICATION)
        assert result['qualification'] == QUALIFICATION
        assert set(result['pairs']) == set(ENDPOINTS)
        restored = migration.read_preparation(tmp_path, result['reference_path'], market='alpaca')
        assert restored['qualification'] == QUALIFICATION
        assert restored['pairs'] == result['pairs']
    else:
        with pytest.raises(ValueError):
            migration.prepare(tmp_path, 'old', market='alpaca', qualification=QUALIFICATION)


def proofs(package_id):
    manifest = {'package_id': package_id}
    pair = deepcopy(ENDPOINTS[package_id])
    for proof, runtime in zip(pair, ('old', 'new'), strict=True):
        proof.update(manifest=manifest, binding=dict(package_id=package_id, runtime_sha256=runtime),
                     dependencies={'numpy': 'same'}, interpreter={'stdlib': 'same'})
    return pair


@pytest.mark.parametrize('package_id', ENDPOINTS)
@pytest.mark.parametrize('defect', [None, 'endpoint', 'closure', 'package', 'reverse', 'dependency', 'binding'])
def test_exact_four_package_financial_endpoints(package_id, defect):
    old, new = proofs(package_id)
    manifest = old['manifest']
    if defect == 'endpoint':
        new['sources']['factorlab.integrations.alpaca.models'] = 'unreviewed'
    elif defect == 'closure':
        new['compute_closure'].append('factorlab.unreviewed')
    elif defect == 'package':
        manifest['package_id'] = 'unknown'
    elif defect == 'reverse':
        old, new = new, old
    elif defect == 'dependency':
        new['dependencies']['numpy'] = 'changed'
    elif defect == 'binding':
        new['binding']['configuration'] = 'changed'
    if defect is None:
        migration._require_transition(old, new, manifest, QUALIFICATION)
        with pytest.raises(ValueError, match='unproved runtime compatibility'):
            migration._require_transition(old, new, manifest, None)
    else:
        with pytest.raises(ValueError):
            migration._require_transition(old, new, manifest, QUALIFICATION)


@pytest.mark.parametrize('price,asset,short,expected', [
    ('2.49', '30', False, '1'), ('2.50', '30', False, '.5'),
    ('4', '30', False, '.5'), ('6', '30', False, '.5'),
    ('6.01', '30', False, '.3'), ('4', '80', False, '.8'),
    ('4', '30', True, '1'), ('5', '30', True, '1'),
    ('20', '30', True, '.3'),
])
def test_qualified_maintenance_boundaries_and_asset_overrides(price, asset, short, expected):
    from decimal import Decimal as D
    from factorlab.integrations.alpaca.models import maintenance_rate
    assert maintenance_rate(D(price), short=short, asset_requirement=D(asset)) == D(expected)


@pytest.mark.parametrize('defect', ['missing', 'extra', 'duplicate', 'market', 'name'])
def test_exact_population_rejects_other_fleets(defect):
    active = {str(n): {'package_id': package} for n, package in enumerate(ENDPOINTS)}
    market, qualification = 'alpaca', QUALIFICATION
    if defect == 'missing':
        active.pop('0')
    elif defect == 'extra':
        active['4'] = {'package_id': 'other'}
    elif defect == 'duplicate':
        active['0'] = active['1']
    elif defect == 'market':
        market = 'binance'
    else:
        qualification = 'unknown'
    with pytest.raises(ValueError):
        migration._require_population(active, market, qualification)


@pytest.mark.parametrize('defect', ['endpoint', 'closure', 'population', 'outstanding', 'missing_database'])
def test_qualified_full_admission_revalidates_preparation(tmp_path, monkeypatch, defect):
    from factorlab.integrations.alpaca import cloud_runtime
    database, prepared, _ = four_prepared(tmp_path, monkeypatch)
    monkeypatch.setattr(cloud_runtime, 'private_root', lambda root: tmp_path)
    monkeypatch.setattr(cloud_runtime, 'owner_lock', lambda root: nullcontext())
    prepared['pairs'] = {key: list(pair) for key, pair in prepared['pairs'].items()}
    prepared['full'] = dict(previous_python='old', previous_source=str(tmp_path), releases=str(tmp_path / 'releases'))
    def probe(python, path, **kwargs):
        result = deepcopy(prepared['pairs'][Path(path).name][0 if python == 'old' else 1])
        if python != 'old':
            if defect == 'endpoint':
                result['sources']['factorlab.integrations.alpaca.models'] = 'changed'
            elif defect == 'closure':
                result['compute_closure'].append('changed')
        return result
    monkeypatch.setattr(migration, 'probe', probe)
    if defect == 'population':
        with closing(DeploymentStore(database)) as registry:
            registry.db.execute("UPDATE instance_deployment SET active=NULL WHERE instance_id='four'")
            registry.db.commit()
    elif defect == 'outstanding':
        monkeypatch.setattr(DeploymentStore, 'outstanding', lambda *args: ['pending'])
    elif defect == 'missing_database':
        database.unlink()
    with pytest.raises(ValueError):
        migration.admit(tmp_path, prepared, market='alpaca')
    assert json.loads(prepared['reference_path'].read_text()).get('status') != 'admitted'


def test_named_admission_preserves_historical_financing_account(tmp_path, monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace
    from decimal import Decimal
    from factorlab.trading.storage import PaperStore
    from factorlab.integrations.alpaca.signal_account import signal_allocation
    from test_alpaca_signal_account import snapshot, AT
    _, prepared, _ = four_prepared(tmp_path, monkeypatch)
    store = PaperStore(tmp_path / 'portfolio.sqlite3')
    try:
        key = 'financing-basis:' + sha256(b'account').hexdigest() + ':' + AT.isoformat()
        store.db.execute('INSERT INTO events VALUES (?,?)', (key, dumps(snapshot())))
        store.db.commit()
        view = SimpleNamespace(db=store.db, allocation_basis=lambda *args:
                               dict(allocation_id='allocation', capital=Decimal(100)))
        before = signal_allocation(view, 'account', 'owner', AT)
        rows = store.db.execute('SELECT * FROM events').fetchall()
        migration.admit(tmp_path, prepared, market='alpaca')
        assert signal_allocation(view, 'account', 'owner', AT) == before
        assert store.db.execute('SELECT * FROM events').fetchall() == rows
        assert before['positions'] == {'ABC': Decimal(2)}
        assert before['cash'] == Decimal(80)
        assert before['margin_call'] is True
    finally:
        store.db.close()


def four_prepared(tmp_path, monkeypatch):
    database, prepared = prepared_batch(tmp_path, monkeypatch)
    owners = ('one', 'two', 'three', 'four')
    pairs, pins = {}, {}
    with closing(DeploymentStore(database)) as registry:
        registry.db.execute('DELETE FROM instance_runtime_bindings')
        for n, (owner, original_id) in enumerate(zip(owners, ENDPOINTS, strict=True), start=3):
            manifest, _ = package(tmp_path, version=str(n))
            package_id = manifest['package_id']
            pins[package_id] = migration._P18_ALPACA_ENDPOINTS[original_id]
            registry.register_package(manifest)
            if owner not in ('one', 'two'):
                registry.register_instance(binding(owner))
            old, new = proofs(original_id)
            old['manifest'] = new['manifest'] = manifest
            old['binding']['package_id'] = new['binding']['package_id'] = package_id
            pairs[package_id] = old, new
            registry.db.execute('UPDATE instance_deployment SET active=?,stable=?,checkpoint=?,watermark=? WHERE instance_id=?',
                (package_id, package_id, '{"preserved":"checkpoint"}', 'original-watermark', owner))
            registry.db.execute('INSERT INTO instance_runtime_bindings VALUES(?,?,?)',
                (owner, package_id, dumps(old['binding'])))
            registry.db.execute('INSERT INTO instance_decisions VALUES(?,?,?,?,?)',
                (owner, package_id, 'original-watermark', 'original-input',
                 dumps(dict(binding=binding(owner), event={'event_id': 'original-watermark'},
                            decision={'targets': {'AAPL': '5'}}, checkpoint={'preserved': 'checkpoint'}))))
            registry.db.execute('INSERT INTO instance_dispatches VALUES(?,?,?)',
                (owner, package_id, 'original-watermark'))
        registry.db.commit()
        prepared.update(active=migration._active(registry), pairs=pairs, qualification=QUALIFICATION)
        baseline = {table: list(registry.db.execute('SELECT * FROM ' + table)) for table in
                    ('instance_deployment', 'instance_runtime_bindings', 'instance_decisions', 'instance_dispatches')}
    monkeypatch.setattr(migration, '_P18_ALPACA_ENDPOINTS', pins)
    monkeypatch.setattr(migration, 'read_package', lambda path: (pairs[path.name][1]['manifest'], {}))
    return database, prepared, baseline


@pytest.mark.parametrize('failed_owner', ['one', 'two', 'three', 'four'])
@pytest.mark.parametrize('full', [False, True])
def test_named_admission_rolls_back_and_retries_without_rewriting_state(tmp_path, monkeypatch, failed_owner, full):
    database, prepared, baseline = four_prepared(tmp_path, monkeypatch)
    if full:
        from factorlab.integrations.alpaca import cloud_runtime
        monkeypatch.setattr(cloud_runtime, 'private_root', lambda root: tmp_path)
        monkeypatch.setattr(cloud_runtime, 'owner_lock', lambda root: nullcontext())
        prepared['pairs'] = {key: list(pair) for key, pair in prepared['pairs'].items()}
        prepared['full'] = dict(previous_python='old', previous_source=str(tmp_path), releases=str(tmp_path / 'releases'))
        monkeypatch.setattr(migration, 'probe', lambda python, path, **kwargs:
                            deepcopy(prepared['pairs'][Path(path).name][0 if python == 'old' else 1]))
        folder = tmp_path / 'runtime-admissions'
        folder.mkdir()
        path = folder / 'full.json'
        proof = {key: prepared[key] for key in ('full', 'active', 'pairs', 'qualification')}
        path.write_text(json.dumps(dict(status='prepared', paths=[], references=[],
                                        proof=json.loads(dumps(dict(proof, market='alpaca'))))))
        prepared = migration.read_preparation(tmp_path, path, market='alpaca')
    original = DeploymentStore.admit_runtime_upgrade
    def fail(self, *args):
        if self.instance_id == failed_owner:
            raise ValueError('injected admission failure')
        return original(self, *args)
    monkeypatch.setattr(DeploymentStore, 'admit_runtime_upgrade', fail)
    with pytest.raises(ValueError, match='injected admission failure'):
        migration.admit(tmp_path, prepared, market='alpaca')
    with closing(DeploymentStore(database)) as registry:
        assert registry.db.execute('SELECT count(*) FROM instance_runtime_admissions').fetchone()[0] == 0
        for table, rows in baseline.items():
            assert list(registry.db.execute('SELECT * FROM ' + table)) == rows
    monkeypatch.setattr(DeploymentStore, 'admit_runtime_upgrade', original)
    assert all(row['admission_created'] for row in migration.admit(tmp_path, prepared, market='alpaca'))
    assert not any(row['admission_created'] for row in migration.admit(tmp_path, prepared, market='alpaca'))
    with closing(DeploymentStore(database)) as registry:
        assert registry.db.execute('SELECT count(*) FROM instance_runtime_admissions').fetchone()[0] == 4
        for table, rows in baseline.items():
            assert list(registry.db.execute('SELECT * FROM ' + table)) == rows
