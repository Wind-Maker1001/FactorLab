"""Synthetic history faults and the scheduled Alpaca backup/restore boundary."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from factorlab.integrations import disaster_recovery as recovery
from factorlab.integrations.alpaca import AlpacaAdapter, AlpacaConfig, PaperHTTP
from factorlab.integrations.alpaca.cloud_runtime import RuntimeStore, owner_lock
from factorlab.integrations.alpaca.models import instant
from test_alpaca_execution import Official, order


NOW = datetime(2026, 12, 10, 15, tzinfo=timezone.utc)
START = datetime(2020, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def service_umask():
    previous = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(previous)


class RetainedHistory(Official):
    def __init__(self, count):
        super().__init__()
        self.requests = []
        self.interrupt_token = None
        for index in range(count):
            self.add(f'{index:06d}', START + timedelta(seconds=index))

    def add(self, key, at):
        at = at.isoformat()
        row = order(key, filled='0.1', average='100', status='filled', time=at)
        row.update(created_at=at, submitted_at=at)
        self.orders[key] = row
        self.activities.append(dict(id='fill-' + key, order_id=row['id'], transaction_time=at,
                                    qty='0.1', price='100', symbol='AAPL', side='buy'))

    def __call__(self, method, path, params, body):
        assert method == 'GET', 'recovery must not write to the broker'
        self.requests.append((path, deepcopy(params)))
        if path == '/v2/account/activities':
            return 200, []
        if path == '/v2/account/activities/FILL':
            if params.get('page_token') == self.interrupt_token and self.interrupt_token is not None:
                raise KeyboardInterrupt('injected page request interruption')
            rows = sorted(self.activities, key=lambda row: (instant(row['transaction_time']), row['id']))
            if params.get('after'):
                rows = [row for row in rows if instant(row['transaction_time']) > instant(params['after'])]
            if params.get('until'):
                rows = [row for row in rows if instant(row['transaction_time']) < instant(params['until'])]
            if params.get('page_token'):
                position = next(i for i, row in enumerate(rows) if row['id'] == params['page_token'])
                rows = rows[position + 1:]
            return 200, deepcopy(rows[:params['page_size']])
        if path == '/v2/orders':
            rows = list(self.orders.values())
            if params.get('status') == 'open':
                rows = [row for row in rows if row['status'] not in {'filled', 'canceled', 'expired', 'rejected'}]
            for field, compare in [('after', lambda left, right: left > right),
                                   ('until', lambda left, right: left < right)]:
                if params.get(field):
                    rows = [row for row in rows if compare(instant(row['submitted_at']), instant(params[field]))]
            return 200, deepcopy(sorted(rows, key=lambda row: row['submitted_at'], reverse=True)[:params['limit']])
        if path.startswith('/v2/orders/'):
            return 200, deepcopy(next(row for row in self.orders.values() if path.endswith('/' + row['id'])))
        return super().__call__(method, path, params, body)


def adapter(path, official, **kwargs):
    return AlpacaAdapter(PaperHTTP(AlpacaConfig('offline', 'offline'), transport=official), path,
                         clock=lambda: NOW, **kwargs)


@pytest.mark.parametrize('interruption', ['request', 'checkpoint'])
def test_history_sweep_interrupted_page_restart_late_records_and_duplicates(tmp_path, monkeypatch, interruption):
    official = RetainedHistory(250)
    official.activities.append(deepcopy(official.activities[0]))
    path = tmp_path / 'account.sqlite3'
    instance = adapter(path, official, history_pages=3)
    original_put = instance.store.put
    committed = []

    def checkpoint(key, payload):
        if key == 'history-sweep':
            if committed and interruption == 'checkpoint':
                raise KeyboardInterrupt('injected history checkpoint interruption')
            committed.append(deepcopy(payload))
            if interruption == 'request':
                official.interrupt_token = payload['token']
        original_put(key, payload)

    monkeypatch.setattr(instance.store, 'put', checkpoint)
    with pytest.raises(KeyboardInterrupt, match='injected'):
        instance._history_step(NOW.isoformat())
    assert len(committed) == 1
    assert instance.store.get('history-sweep') == committed[0]
    assert committed[0]['token'] == 'fill-000098'
    assert len(instance.store.activities()) == 99
    assert instance.store.activity_totals('exchange-000099') == (Decimal(0), Decimal(0))
    instance.close()

    official.interrupt_token = None
    official.add('late-before', START + timedelta(microseconds=1))
    official.add('late-after', START + timedelta(seconds=220, microseconds=1))
    official.requests.clear()
    instance = adapter(path, official, history_pages=1)
    instance._history_step(NOW.isoformat())
    assert official.requests[0][1]['page_token'] == committed[0]['token']
    assert instance.store.activity_totals('exchange-000099') == (Decimal('.1'), Decimal(10))
    instance.close()

    instance = adapter(path, official, history_pages=1)
    instance._history_step(NOW.isoformat())
    assert instance.store.get('history-sweep')['round'] == 1
    assert instance.store.activity_totals('exchange-late-after') == (Decimal('.1'), Decimal(10))
    assert instance.store.activity_totals('exchange-late-before') == (Decimal(0), Decimal(0))
    instance.close()

    # Two complete, finite rounds each restart after every retained-history page.
    for _ in range(6):
        instance = adapter(path, official, history_pages=1)
        instance._history_step(NOW.isoformat())
        instance.close()
    instance = adapter(path, official)
    assert instance.store.get('history-sweep')['round'] == 3
    assert len(instance.store.activities()) == 252
    for row in official.orders.values():
        assert instance.store.activity_totals(row['id']) == (Decimal('.1'), Decimal(10))
    assert instance.recover().reconciled
    assert len(instance.store.activities()) == 252
    assert instance.query_order('late-before').fill_price == Decimal(100)
    assert instance.query_order('late-before').fill_price is None
    instance.close()


@pytest.mark.skipif(sys.platform != 'linux', reason='actual Alpaca backup ownership uses Linux fcntl')
def test_scheduled_alpaca_backup_verify_restore_preserves_history_and_startup_quarantine(tmp_path, monkeypatch, service_umask):
    storage = recovery.storage
    monkeypatch.setattr(storage, 'machine_id', lambda: '1' * 32)
    source = tmp_path / 'source'
    source.mkdir(mode=0o700)
    official = RetainedHistory(101)
    instance = adapter(source / 'account.sqlite3', official)
    assert instance.recover().reconciled
    history = instance.store.get('history-sweep')
    through = instance.store.get('recovery-through')
    instance.close()
    runtime = RuntimeStore(source)
    runtime.put('durable-control', {'state': 'PAUSED', 'decision': 'original-decision'})
    runtime.db.close()
    for file in source.iterdir():
        if file.is_file():
            file.chmod(0o600)
    backups = tmp_path / 'backups'
    backups.mkdir(mode=0o700)
    release = tmp_path / ('a' * 40)
    release.mkdir(mode=0o700)
    recovery_file = tmp_path / 'maintenance.json'

    class OfflineRunner:
        def __init__(self):
            self.calls = []

        def is_unit_active(self, unit):
            assert unit == recovery.ALPACA_UNIT
            return True

        def stop_unit(self, unit):
            assert unit == recovery.ALPACA_UNIT
            self.calls.append('stop')

        def start_unit(self, unit):
            assert unit == recovery.ALPACA_UNIT
            self.calls.append('start')

        def run_python_module(self, module, args, **kwargs):
            assert module == recovery.MODULE
            self.calls.append(args[0])
            def argument(name):
                return args[args.index(name) + 1]
            if args[0] == 'snapshot':
                assert argument('--market') == 'alpaca'
                assert '--periodic' in args
                with storage.periodic_recovery_snapshot(
                    Path(argument('--state-root')), Path(argument('--destination')), 'alpaca',
                    argument('--revision'), compressed=True,
                ) as complete:
                    kwargs['on_snapshot_ready']()
                    root = complete()
                result = {'path': str(root)}
            elif args[0] == 'describe':
                result = storage.verify_snapshot(Path(argument('--backup')))
            else:
                assert args[0] == 'cleanup-periodic'
                storage.cleanup_snapshot_workspaces(backups, Path(argument('--destination')).name)
                result = {'cleaned': True}
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps(result))

    runner = OfflineRunner()
    result = recovery.scheduled_alpaca_backup(source, backups, release, recovery_file, 1, runner)
    assert result['verified']
    assert runner.calls == ['stop', 'snapshot', 'start', 'describe', 'cleanup-periodic']
    assert not recovery_file.exists()
    backup = Path(result['path'])
    manifest = storage.verify_snapshot(backup)
    assert manifest['market'] == 'alpaca'
    assert {'account.sqlite3', 'runtime.sqlite3'} <= set(manifest['files'])
    shutil.rmtree(source)
    restored = storage.restore_verified_state(backup, tmp_path / 'restored', manifest)
    instance = adapter(restored / 'account.sqlite3', official)
    assert instance.store.get('history-sweep') == history
    assert instance.store.get('recovery-through') == through
    assert len(instance.store.activities()) == 101
    assert instance.recover().reconciled
    assert len(instance.store.activities()) == 101
    assert instance.query_order('000000').fill_price == Decimal(100)
    instance.close()
    runtime = RuntimeStore(restored)
    assert runtime.get('durable-control') == {'state': 'PAUSED', 'decision': 'original-decision'}
    runtime.db.close()
    with pytest.raises(PermissionError, match='quarantined or sealed'), owner_lock(restored):
        pytest.fail('a periodic restore acquired normal execution ownership')


@pytest.mark.skipif(sys.platform != 'linux', reason='actual Alpaca ownership uses Linux fcntl')
def test_final_seal_real_get_catchup_and_normal_owner_startup(tmp_path, monkeypatch, service_umask):
    from factorlab.integrations.alpaca import disaster_recovery as alpaca_recovery
    from factorlab.integrations.alpaca.cloud_runtime import Supervisor
    from factorlab.trading.portfolio_execution import PortfolioStore

    storage = recovery.storage
    monkeypatch.setattr(storage, 'machine_id', lambda: '1' * 32)
    source = tmp_path / 'source'
    source.mkdir(mode=0o700)
    official = RetainedHistory(0)
    instance = adapter(source / 'account.sqlite3', official)
    assert instance.recover().reconciled
    instance.close()
    PortfolioStore(source / 'portfolio.sqlite3').close()
    observed = datetime.now(timezone.utc)
    runtime = RuntimeStore(source)
    runtime.report(observed, dict(source='ALPACA_PAPER_ACCOUNT', cash='1000',
        cash_request_started_at=observed.isoformat(), cash_observed_at=observed.isoformat()))
    runtime.db.close()
    for file in source.iterdir():
        if file.is_file():
            file.chmod(0o600)
    configuration = tmp_path / 'configuration'
    configuration.write_text('offline-only', encoding='utf-8')
    target = tmp_path / 'new-owner'
    revision = 'a' * 40
    backup = storage.recovery_snapshot(source, tmp_path / 'sealed', 'alpaca', revision,
        configuration_sha256=storage.file_sha256(configuration),
        final_target=recovery._target('2' * 32, target))
    with pytest.raises(PermissionError, match='quarantined or sealed'), owner_lock(source):
        pytest.fail('sealed source restarted')
    monkeypatch.setattr(storage, 'machine_id', lambda: '2' * 32)
    # The synthetic fence replaces external administrator attestation, not ledger checks.
    monkeypatch.setattr(recovery, '_assert_fence', lambda *_: {'mechanism': 'test-durable-fence'})
    monkeypatch.setenv('FACTORLAB_ALPACA_SECRET_FILE', str(tmp_path / 'unused-secret'))
    monkeypatch.setattr(alpaca_recovery, 'credential_config', lambda _: AlpacaConfig('offline', 'offline'))
    def observation_http(config):
        http = PaperHTTP(config, transport=official)
        http.calls = 0
        return http
    monkeypatch.setattr(alpaca_recovery, 'RecoveryHTTP', observation_http)
    result = recovery.take_over(backup, target, fence_file=tmp_path / 'fence',
                               revision=revision, configuration=configuration)
    assert result['published_for_execution']
    assert result['ledger']['reconciled']
    assert result['ledger']['cash_residual'] == '0'
    assert not (target / storage._QUARANTINE).exists()
    with owner_lock(target):
        supervisor = Supervisor(target, AlpacaConfig('offline', 'offline'))
        supervisor.adapter.http = PaperHTTP(AlpacaConfig('offline', 'offline'), transport=official)
        try:
            assert supervisor.adapter.recover().reconciled
            supervisor.publish()
        finally:
            supervisor.adapter.close()
            supervisor.store.db.close()
    assert official.posts == 0
