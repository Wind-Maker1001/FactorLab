from copy import deepcopy

import pytest

from tools.migrate_p16_01_binance_recovery import HELPER, REPAIRED, frozen_replays, qualify
from test_confirmation_replay import Store, observation
from factorlab.strategies.identity import content_identity
from test_strategy_protocol_v2 import spec


def test_exact_repair_rejects_unrelated_sources_and_compute_changes():
    old = dict(binding={'runtime_sha256': 'old'}, manifest={'package_id': 'original'},
        sources={name: 'old-' + name for name in REPAIRED - {HELPER}}, dependencies={}, interpreter={})
    new = deepcopy(old)
    new['binding']['runtime_sha256'] = 'new'
    new['sources'] = {name: 'new-' + name for name in REPAIRED}
    transition = {'source_pairs': {name: dict(previous=old['sources'].get(name),
        replacement=new['sources'][name]) for name in REPAIRED}}
    closure = {'factorlab.strategies.decision_runtime'}
    qualify(old, new, old['manifest'], closure, closure | {HELPER}, transition)
    for category in ('sources', 'dependencies', 'interpreter'):
        changed = deepcopy(new)
        changed[category]['unrelated'] = 'changed'
        with pytest.raises(ValueError):
            qualify(old, changed, old['manifest'], closure, closure | {HELPER}, transition)
    with pytest.raises(ValueError, match='compute closure'):
        qualify(old, new, old['manifest'], closure, closure | {HELPER, 'other'}, transition)


@pytest.mark.parametrize('defect', [None, 'source', 'population', 'closure', 'dependencies', 'interpreter'])
def test_account_recovery_qualification_is_exact(defect):
    from tools.migrate_p16_01_binance_recovery import qualify_account_recovery
    name = 'factorlab.integrations.binance_futures_trading.demo_grid_supervisor'
    old = dict(binding={'runtime_sha256': 'old'}, manifest={'package_id': 'original'},
        sources={name: 'old'}, dependencies={}, interpreter={})
    new = deepcopy(old)
    new['sources'][name] = 'new'
    transition = {'source_pairs': {name: dict(previous='old', replacement='new')}}
    closure = {name}
    replacement_closure = closure
    if defect == 'source':
        new['sources'][name] = 'other'
    elif defect == 'population':
        transition['source_pairs']['other'] = dict(previous='old', replacement='new')
    elif defect == 'closure':
        replacement_closure = closure | {'other'}
    elif defect in {'dependencies', 'interpreter'}:
        new[defect]['other'] = 'changed'
    if defect is None:
        qualify_account_recovery(old, new, old['manifest'], closure, replacement_closure, transition)
    else:
        with pytest.raises(ValueError):
            qualify_account_recovery(old, new, old['manifest'], closure, replacement_closure, transition)


@pytest.mark.parametrize('defect', [None, 'economics', 'uncommitted', 'nonterminal', 'bar'])
def test_frozen_preflight_requires_original_committed_equivalent(tmp_path, monkeypatch, defect):
    import tools.migrate_p16_01_binance_recovery as migration
    store = Store(tmp_path / 'journal.sqlite3')
    original = observation('recovery', 'original')
    if defect != 'uncommitted':
        store.commit_decision('package', 'original', content_identity(original),
            dict(kind='orders', state=store.checkpoint), event=original,
            expected_checkpoint=store.checkpoint, expected_watermark=None, model=None)
    strategy_spec = spec('orders', data=dict(data_types=['order_event'], history_limit=1,
        historical_observations=False))
    monkeypatch.setattr(migration, 'manifest_spec', lambda _: strategy_spec)
    store.manifest = lambda _: {}
    event = observation('rest', 'duplicate')
    report = event['symbols']['AAPL']['observations']['order_event']['payload']
    if defect == 'economics':
        report['cumulative_fee'] += 1
    elif defect == 'nonterminal':
        from factorlab.trading import OrderStatus
        report['status'] = OrderStatus.NEW
    elif defect == 'bar':
        event['data_type'] = 'bar'
    before = store.db.total_changes
    if defect is None:
        assert frozen_replays(store, 'package', [event]) == [(event, content_identity(event))]
    else:
        with pytest.raises(ValueError):
            frozen_replays(store, 'package', [event])
    assert store.db.total_changes == before
    assert store.checkpoint['inventory'] == '104'
    store.db.close()


@pytest.mark.parametrize('fail_last', [False, True])
@pytest.mark.parametrize('account_recovery', [False, True])
def test_all_instances_preflight_before_any_recovery_write(tmp_path, monkeypatch, fail_last, account_recovery):
    import tools.migrate_p16_01_binance_recovery as migration
    from contextlib import nullcontext
    calls = []

    class View:
        instance_id = 'one'

        def close(self):
            pass

        def snapshot(self):
            return dict(active='package', checkpoint={'inventory': 104}, watermark='old')

        def pending(self):
            return None

        def activation_callback(self):
            return None

        def outstanding(self, _):
            return []

        def manifest(self, _):
            return {}

        def atomic(self):
            return nullcontext()

        def _require_unreplicated_decision_write(self):
            pass

        def _runtime_binding(self, _):
            return {}

        def _require_runtime_binding(self, *args):
            pass

        def commit_decision(self, *args, **kwargs):
            calls.append(('commit', self.instance_id, args[3]))
            return {}

        def acknowledge(self, _):
            calls.append(('ack', self.instance_id))

        def admit_runtime_upgrade(self, *args):
            calls.append(('admit', self.instance_id))
            return True

    class Registry:
        def __init__(self, _):
            pass

        def close(self):
            pass

        def instances(self):
            return [dict(instance_id=n, binding={}) for n in ('one', 'two')]

        def for_instance(self, owner):
            view = View()
            view.instance_id = owner
            return view

    def preflight(view, *args):
        calls.append(('preflight', view.instance_id))
        if fail_last and view.instance_id == 'two':
            raise ValueError('last instance failed')
        return [(dict(event_id='duplicate'), 'identity')]

    monkeypatch.setattr(migration, 'operator_lock', lambda _: nullcontext())
    monkeypatch.setattr(migration, 'DeploymentStore', Registry)
    monkeypatch.setattr(migration, 'policy_probe', lambda *a, **k: ({'binding': {}}, set()))
    monkeypatch.setattr(migration, 'qualify', lambda *a: None)
    monkeypatch.setattr(migration, 'qualify_account_recovery', lambda *a: None)
    monkeypatch.setattr(migration, '_events', lambda *a: [])
    checked = set()
    def drained(view, *args):
        if account_recovery and view.instance_id not in checked:
            preflight(view)
            checked.add(view.instance_id)
    monkeypatch.setattr(migration, 'require_drained', drained)
    monkeypatch.setattr(migration, 'frozen_replays', preflight)
    if fail_last:
        with pytest.raises(ValueError, match='last instance'):
            migration.migrate(tmp_path, 'previous', {}, previous_source=tmp_path,
                account_recovery=account_recovery)
        assert calls == [('preflight', 'one'), ('preflight', 'two')]
    else:
        result = migration.migrate(tmp_path, 'previous', {}, previous_source=tmp_path,
                account_recovery=account_recovery)
        assert calls[:2] == [('preflight', 'one'), ('preflight', 'two')]
        assert len(result) == 2
        assert [c[0] for c in calls[2:]] == (['admit'] * 2 if account_recovery
                                                else ['commit', 'ack', 'admit'] * 2)
        for call in calls:
            if call[0] == 'commit':
                assert call[2]['state'] == {'inventory': 104}
                assert not call[2]['orders'] and not call[2]['cancellations']


@pytest.mark.parametrize('defect', [None, 'manual', 'target', 'phase', 'cause', 'economics', 'predecessor'])
def test_only_proven_duplicate_worker_rollback_can_be_retired(tmp_path, defect):
    import json
    from tools.migrate_p16_01_binance_recovery import recoverable_rollback
    store = Store(tmp_path / 'journal.sqlite3')
    original = observation('recovery', 'original')
    store.commit_decision('package', 'original', content_identity(original),
        dict(kind='orders', state=store.checkpoint), event=original,
        expected_checkpoint=store.checkpoint, expected_watermark=None, model=None)
    switch = dict(id=7, phase='ROLLBACK', selection=None, old='package', new='previous',
        policy='wait_flat', boot='', reason='WAIT_OLD_POSITIONS', watermark='original')
    cause = dict(old='package', new='previous', failed_new='package',
        reason='STRATEGY_FAILED:StrategyWorkerError')
    event = observation('rest', 'duplicate')
    if defect == 'manual':
        switch['selection'] = 'operator-promotion'
    elif defect == 'target':
        switch['new'] = 'another'
    elif defect == 'phase':
        switch['phase'] = 'DRAINING'
    elif defect == 'cause':
        cause['reason'] = 'MODEL_ERROR'
    elif defect == 'economics':
        event['symbols']['AAPL']['observations']['order_event']['payload']['cumulative_fee'] += 1
    elif defect == 'predecessor':
        switch['watermark'] = 'uncommitted'
    store.db.execute('CREATE TABLE instance_switch_events(instance_id TEXT,switch_id INTEGER,event TEXT,payload TEXT,seq INTEGER)')
    store.db.execute('INSERT INTO instance_switch_events VALUES(?,?,?,?,?)',
        ('one', 7, 'ROLLBACK_REQUESTED', json.dumps(cause), 1))
    store.pending = lambda: switch
    store.snapshot = lambda: dict(active='package', stable='package', previous='previous')
    before = store.db.total_changes
    if defect is None:
        assert recoverable_rollback(store, 'package', [(event, content_identity(event))]) == switch
    else:
        with pytest.raises(ValueError):
            recoverable_rollback(store, 'package', [(event, content_identity(event))])
    assert store.db.total_changes == before
    store.db.close()


@pytest.mark.parametrize('automatic_rollback', [False, True])
@pytest.mark.parametrize('admission_failure', [False, True])
def test_recovery_uses_real_sqlite_transaction_and_receipt_apis(tmp_path, monkeypatch, automatic_rollback, admission_failure):
    import json
    from contextlib import closing, nullcontext
    from factorlab.strategies.deployment import DeploymentStore
    from factorlab.trading.storage import dumps
    import tools.migrate_p16_01_binance_recovery as migration
    original = observation('recovery', 'original')
    duplicate = observation('rest', 'duplicate')
    checkpoint = {'inventory': 104, 'reverse_order': 'unchanged'}
    database = tmp_path / 'strategy-deployment.sqlite3'
    with closing(DeploymentStore(database)) as registry:
        registry.db.execute('INSERT INTO strategy_registry VALUES(?,?,?)',
            ('one', json.dumps(original['binding']), None))
        registry.db.execute('INSERT INTO instance_deployment VALUES(?,?,?,?,?,?,?)',
            ('one', 1, 'package', 'package', 'previous', json.dumps(checkpoint), 'original'))
        registry.db.execute('INSERT INTO packages VALUES(?,?)', ('package', '{}'))
        receipt = dict(binding=original['binding'], package_id='package', event_id='original',
            input_identity=content_identity(original), event=original,
            decision=dict(kind='orders', state=checkpoint))
        registry.db.execute('INSERT INTO instance_decisions VALUES(?,?,?,?,?)',
            ('one', 'package', 'original', content_identity(original), dumps(receipt)))
        registry.db.execute('INSERT INTO instance_dispatches VALUES(?,?,?)', ('one', 'package', 'original'))
        if automatic_rollback:
            registry.db.execute('INSERT INTO instance_switches '
                '(id,instance_id,selection,old,new,phase,mode,policy,watermark,boot,reason,created,updated) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (7, 'one', None, 'package', 'previous',
                'ROLLBACK', 'hot', 'wait_flat', 'original', '', 'WAIT_OLD_POSITIONS', 1, 1))
            registry.db.execute('INSERT INTO instance_switch_events '
                '(instance_id,switch_id,at,event,payload) VALUES(?,?,?,?,?)',
                ('one', 7, 1, 'ROLLBACK_REQUESTED', json.dumps(dict(old='package', new='previous',
                    failed_new='package', reason='STRATEGY_FAILED:StrategyWorkerError'))))
        registry.db.commit()
    monkeypatch.setattr(migration, 'operator_lock', lambda _: nullcontext())
    monkeypatch.setattr(migration, 'policy_probe', lambda *a, **k: ({'binding': {}}, set()))
    monkeypatch.setattr(migration, 'qualify', lambda *a: None)
    monkeypatch.setattr(migration, '_events', lambda *a: iter([duplicate]))
    monkeypatch.setattr(migration, 'manifest_spec', lambda _: spec('orders', data=dict(
        data_types=['order_event'], history_limit=1, historical_observations=False)))
    def admit(self, *args):
        with self.atomic():
            if admission_failure:
                raise ValueError('admission failed after recovery writes')
            return True
    monkeypatch.setattr(DeploymentStore, 'admit_runtime_upgrade', admit)
    monkeypatch.setattr(DeploymentStore, '_require_runtime_binding', lambda *args: None)
    if admission_failure:
        with pytest.raises(ValueError, match='admission failed'):
            migration.migrate(tmp_path, 'previous-python', {}, previous_source=tmp_path)
        with closing(DeploymentStore(database, instance_id='one')) as view:
            assert view.snapshot()['checkpoint'] == checkpoint
            assert view.snapshot()['watermark'] == 'original'
            assert (view.pending() is not None) == automatic_rollback
            assert view.decision('package', 'duplicate', content_identity(duplicate)) is None
            assert view.db.execute('SELECT COUNT(*) FROM instance_dispatches').fetchone()[0] == 1
        return
    result = migration.migrate(tmp_path, 'previous-python', {}, previous_source=tmp_path)
    assert result[0]['equivalent_terminal_receipts'] == 1
    with closing(DeploymentStore(database, instance_id='one')) as view:
        assert view.snapshot()['checkpoint'] == checkpoint
        assert view.pending() is None
        assert view.outstanding('package') == []
        receipt = view.decision('package', 'duplicate', content_identity(duplicate))
        assert not receipt['decision']['orders'] and not receipt['decision']['cancellations']
